"""Sourcer — resolve a persona's closet manifest to real garment IMAGES (the one new module).

Three interchangeable input modes feed the identical capture stage (plan §2.4 Stage 2). v1 ships
Mode A + Mode B:

  - **Mode A — LOCAL FOLDER** (first-class, zero-network, deterministic): glob a directory of
    images; tag each via a sidecar `manifest.json` OR by convention (subfolder = persona, filename
    tokens = expected garments). Untagged images still run (coverage reads N/A, other axes grade).
    This is the home for curated sets + real D6 device frames.
  - **Mode B — SerpAPI web search** (auto-sourcing for volume): per manifest item, search an image
    engine, fetch the first fetchable URL, cache to disk. `google_shopping` thumbnails -> flat-lay
    (rembg route); `google_images` "man wearing X" -> worn/on-body (FASHN route). Both the search
    and the fetch are INJECTED seams (`search_fn` / `fetch_fn`) so offline tests use fakes; the
    default wiring is live-smoke only.
  - Mode C (Kimi) is deferred (#289).

Every fetched image is cached to disk (`frozen`-for-images): source once, replay forever, zero
network on repeat, deterministic at the capture input. The cache is keyed by (query, engine) so a
persona's images are stable across runs. Images live under `<cache_dir>/images/<sha>.<ext>` with a
`manifest.json` recording origin / query / expected garments / route hint / persona.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# A web SEARCH seam: (query, engine, max_results) -> list of result dicts each carrying an
# "image_url". Matches the mart search shape enough to wire SearchService live; a fake in tests.
SearchFn = Callable[..., list[dict[str, Any]]]
# A FETCH seam: url -> raw image bytes. Default is a browser-UA urllib GET (live only).
FetchFn = Callable[[str], bytes]

_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
_ENGINE_FOR_ROUTE = {"worn": "google_images", "nonworn": "google_shopping"}


@dataclass
class SourcedImage:
    """One resolved image ready for capture, carrying its capture ground-truth tags."""

    sha: str
    image_bytes: bytes
    expected_garments: list[str]  # the query garment(s) — a LOWER bound on what's in-frame
    route_hint: str  # "worn" | "nonworn"
    persona_id: str | None = None
    origin: str = ""  # "local:<path>" | "serpapi:<url>"
    query: str | None = None

    @property
    def frame(self) -> bytes:
        """The bytes the capture stage ingests (alias for clarity at the call site)."""
        return self.image_bytes


# --------------------------------------------------------------------------- #
# Hashing + the on-disk image cache (frozen-for-images)                        #
# --------------------------------------------------------------------------- #
def _sha(image_bytes: bytes) -> str:
    return hashlib.sha256(image_bytes).hexdigest()[:16]


def _ext_for(image_bytes: bytes) -> str:
    """Best-effort extension from magic bytes (so cached files open in a viewer)."""
    if image_bytes[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return ".webp"
    return ".img"


def _query_key(query: str, engine: str) -> str:
    return f"{query.strip().lower()}|{engine}"


class ImageCache:
    """A tiny disk cache: (query, engine) -> sha -> bytes + metadata. The `frozen` pattern applied
    to images so repeat runs cost zero SerpAPI and are deterministic at the capture input."""

    def __init__(self, cache_dir: str | Path):
        self.dir = Path(cache_dir)
        self.images_dir = self.dir / "images"
        self.manifest_path = self.dir / "manifest.json"
        self._manifest: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self.manifest_path.exists():
            try:
                return json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                logger.warning("sourcer cache: unreadable manifest at %s — starting fresh", self.manifest_path)
        return {"by_query": {}, "images": {}}

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(json.dumps(self._manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def get(self, query: str, engine: str) -> SourcedImage | None:
        sha = self._manifest["by_query"].get(_query_key(query, engine))
        if not sha:
            return None
        meta = self._manifest["images"].get(sha)
        if not meta:
            return None
        # Locate the cached bytes by sha (extension recorded in meta).
        path = self.images_dir / f"{sha}{meta.get('ext', '.img')}"
        if not path.exists():
            return None
        return SourcedImage(
            sha=sha,
            image_bytes=path.read_bytes(),
            expected_garments=list(meta.get("expected_garments") or []),
            route_hint=meta.get("route_hint", "worn"),
            persona_id=meta.get("persona"),
            origin=meta.get("origin", ""),
            query=meta.get("query"),
        )

    def put(self, img: SourcedImage, *, engine: str) -> None:
        ext = _ext_for(img.image_bytes)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        (self.images_dir / f"{img.sha}{ext}").write_bytes(img.image_bytes)
        self._manifest["images"][img.sha] = {
            "ext": ext,
            "origin": img.origin,
            "query": img.query,
            "expected_garments": list(img.expected_garments),
            "route_hint": img.route_hint,
            "persona": img.persona_id,
        }
        if img.query is not None:
            self._manifest["by_query"][_query_key(img.query, engine)] = img.sha
        self._save()


# --------------------------------------------------------------------------- #
# Mode A — local folder                                                        #
# --------------------------------------------------------------------------- #
def _tokens_from_filename(name: str) -> list[str]:
    """Convention tagging: filename tokens (minus extension + digits) are the expected garments.
    'white_denim-jacket_02.jpg' -> ['white', 'denim', 'jacket']. A single space-joined phrase is
    also kept so 'denim jacket' matches as one tag downstream."""
    stem = Path(name).stem
    parts = [p for chunk in stem.replace("-", " ").replace("_", " ").split() for p in [chunk] if not p.isdigit()]
    if not parts:
        return []
    return [" ".join(parts)]


def source_local_folder(
    folder: str | Path,
    *,
    persona_id: str | None = None,
    default_route_hint: str = "worn",
) -> list[SourcedImage]:
    """Ingest every image in `folder`. Tags come from a sidecar `manifest.json`
    ({filename: {persona, expected_garments, route_hint}}) when present, else from the filename
    convention. Untagged images still run (expected_garments=[] -> coverage N/A)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"sourcer Mode A: {folder} is not a directory")
    sidecar: dict[str, Any] = {}
    sidecar_path = folder / "manifest.json"
    if sidecar_path.exists():
        try:
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.warning("sourcer Mode A: unreadable sidecar %s — falling back to convention", sidecar_path)

    out: list[SourcedImage] = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in _IMAGE_EXTS or not path.is_file():
            continue
        tags = sidecar.get(path.name, {})
        expected = list(tags.get("expected_garments") or _tokens_from_filename(path.name))
        route = tags.get("route_hint", default_route_hint)
        image_bytes = path.read_bytes()
        out.append(
            SourcedImage(
                sha=_sha(image_bytes),
                image_bytes=image_bytes,
                expected_garments=expected,
                route_hint=route,
                persona_id=tags.get("persona", persona_id),
                origin=f"local:{path.name}",
                query=None,
            )
        )
    return out


# --------------------------------------------------------------------------- #
# Mode B — SerpAPI web search                                                  #
# --------------------------------------------------------------------------- #
def _worn_query(garment: str) -> str:
    """Bias google_images toward on-body shots (FASHN route) — the frame the product camera hits."""
    return f"man wearing {garment} street style outfit"


def _iter_image_urls(results: list[dict[str, Any]]):
    """Yield http image_url strings from search results, serpapi-hosted first (gstatic thumbnails
    are hotlink-protected and often 403 — demote them, mirroring simulate_closet_ingest)."""
    urls = [
        r["image_url"] for r in results if isinstance(r.get("image_url"), str) and r["image_url"].startswith("http")
    ]
    seen: set[str] = set()
    ordered = [u for u in urls if not (u in seen or seen.add(u))]
    ordered.sort(key=lambda u: ("gstatic" in u, "encrypted-tbn" in u))
    return ordered


def source_web_item(
    garment: str,
    route_hint: str,
    *,
    search_fn: SearchFn,
    fetch_fn: FetchFn,
    cache: ImageCache | None = None,
    persona_id: str | None = None,
    max_results: int = 8,
) -> SourcedImage | None:
    """Resolve ONE manifest garment to an image via SerpAPI (cached). Returns None if no candidate
    URL was fetchable (a sourcer miss — the caller counts it; not a capture failure)."""
    engine = _ENGINE_FOR_ROUTE.get(route_hint, "google_images")
    query = _worn_query(garment) if route_hint == "worn" else garment

    if cache is not None:
        hit = cache.get(query, engine)
        if hit is not None:
            return hit

    try:
        results = search_fn(query, engine=engine, max_results=max_results) or []
    except Exception as e:
        # A search error (e.g. the google_images engine not yet wired on SearchService) is a MISS,
        # not a crash — the batch keeps going with whatever else sourced (worn degrades, nonworn
        # via google_shopping still works).
        logger.warning("sourcer: search failed for %r (engine=%s): %s", query, engine, e)
        return None
    for url in _iter_image_urls(results):
        try:
            image_bytes = fetch_fn(url)
        except Exception as e:  # try the next candidate (hotlink 403 / dead URL)
            logger.debug("sourcer: skipping unfetchable %s (%s)", url[:60], e)
            continue
        if not image_bytes:
            continue
        img = SourcedImage(
            sha=_sha(image_bytes),
            image_bytes=image_bytes,
            expected_garments=[garment],
            route_hint=route_hint,
            persona_id=persona_id,
            origin=f"serpapi:{url}",
            query=query,
        )
        if cache is not None:
            cache.put(img, engine=engine)
        return img
    logger.warning("sourcer: no fetchable image for %r (engine=%s)", query, engine)
    return None


# --------------------------------------------------------------------------- #
# Sourcer facade                                                               #
# --------------------------------------------------------------------------- #
@dataclass
class Sourcer:
    """Resolve a persona's manifest to images. Mode A (local) needs no seams; Mode B needs a
    `search_fn` + `fetch_fn` (injected — fakes offline, SearchService live)."""

    cache_dir: str | Path | None = None
    search_fn: SearchFn | None = None
    fetch_fn: FetchFn | None = None
    max_results: int = 8
    misses: list[str] = field(default_factory=list)

    def _cache(self) -> ImageCache | None:
        return ImageCache(self.cache_dir) if self.cache_dir else None

    def source_persona_web(self, persona: Any) -> list[SourcedImage]:
        """Mode B: source every manifest item of a SimPersona from the web (cached)."""
        if self.search_fn is None or self.fetch_fn is None:
            raise ValueError(
                "Sourcer Mode B requires search_fn and fetch_fn (inject fakes offline / SearchService live)"
            )
        cache = self._cache()
        out: list[SourcedImage] = []
        for m in persona.manifest:
            img = source_web_item(
                m.garment,
                m.route_hint,
                search_fn=self.search_fn,
                fetch_fn=self.fetch_fn,
                cache=cache,
                persona_id=persona.persona_id,
                max_results=self.max_results,
            )
            if img is None:
                self.misses.append(f"{persona.persona_id}:{m.garment}")
                continue
            out.append(img)
        return out

    def source_persona_local(self, folder: str | Path, persona: Any) -> list[SourcedImage]:
        """Mode A: ingest a curated folder of this persona's images."""
        return source_local_folder(folder, persona_id=persona.persona_id)


def default_fetch_fn(url: str, *, timeout: int = 20) -> bytes:
    """Live fetch: browser-UA urllib GET (reduces, doesn't eliminate, gstatic hotlink 403s).
    Lazy-imported urllib so importing the module stays cheap."""
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (EuraSimSourcer)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def default_search_fn() -> SearchFn:
    """Live search: wrap the mart SearchService. google_shopping uses the proven product path;
    google_images is the on-body engine (same params-dict pattern reverse_search.py uses). Built
    lazily (needs SERPAPI_KEY) so offline imports don't touch it."""
    from services.mart.search_service import SearchService  # the SerpAPI product-search service

    svc = SearchService()

    def _search(query: str, *, engine: str, max_results: int = 8) -> list[dict[str, Any]]:
        if engine == "google_shopping":
            products = svc.search_products(query, max_results=max_results) or []
            return [p if isinstance(p, dict) else vars(p) for p in products]
        # google_images: on-body photos. `search_images` is the ~40-line SearchService method the
        # live wiring will add (params={"engine":"google_images","q":query}). Until it exists, this
        # degrades to an empty result — a clean sourcer MISS — instead of an AttributeError.
        search_images = getattr(svc, "search_images", None)
        if search_images is None:
            logger.debug("sourcer: google_images engine not wired on SearchService yet — miss")
            return []
        images = search_images(query, max_results=max_results) or []
        return [{"image_url": u} if isinstance(u, str) else u for u in images]

    return _search
