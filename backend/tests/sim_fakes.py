"""Offline fakes for the sim-harness tests — no CV, no DB, no network, no keys.

The whole point of Steps 1-6 is that the loop runs keyless with fakes; these are the injected seams.

  - `photo_bytes(...)` encodes a SCRIPTED photo as bytes, so a `SourcedImage` carries a known
    segmentation. `FakeSegmenter` decodes it into the `(items, meta)` `extract_seen_items` expects
    (its `cutout_png` IS the embedding, mirroring the closet harness's ScenarioSegmenter).
  - `identity_embed` is the trivial embedder (the cutout sentinel is already the vector).
  - `FakeCloset` is an in-memory `closet_items` surrogate (insert / touch / read-active).
  - `FakeReader` is a `ProfileReader` over a seeded identity + a FakeCloset.
  - `make_send_fn(persona, mode)` is a scripted async Eura: 'good' references seen items naturally,
    hedges heard, never claims the unowned; 'bad' does the opposite — so the graders' discrimination
    is provable both ways.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from services.closet.seen_item import SeenItem


# --------------------------------------------------------------------------- #
# Scripted photos + segmenter                                                 #
# --------------------------------------------------------------------------- #
def photo_bytes(
    items: list[dict[str, Any]],
    *,
    image_type: str = "worn",
    items_detected: int | None = None,
    classify_tokens: int | None = None,
) -> bytes:
    """Encode a scripted photo. Each item: {category, color, subcategory, description, embedding,
    is_jewelry?, cutout_missing?}. `items_detected` defaults to len(items) (crop==detected)."""
    payload = {
        "image_type": image_type,
        "items_detected": len(items) if items_detected is None else items_detected,
        "classify_tokens": classify_tokens,
        "items": items,
    }
    return json.dumps(payload).encode("utf-8")


class _FakeExtractedItem:
    def __init__(self, d: dict[str, Any]):
        self.category = d["category"]
        self.cutout_png = None if d.get("cutout_missing") else d.get("embedding")
        self.semantics = {k: d[k] for k in ("subcategory", "base_category", "description", "color") if k in d}
        self.is_jewelry = bool(d.get("is_jewelry", False))


class FakeSegmenter:
    """Decode `photo_bytes` into the segmenter contract. Surfaces `items_detected` + `classify_tokens`
    in meta so the capture instrumentation's crop-delta / token axes have data."""

    def segment(self, frame: bytes) -> tuple[list[_FakeExtractedItem], dict]:
        payload = json.loads(frame.decode("utf-8"))
        items = [_FakeExtractedItem(d) for d in payload["items"]]
        meta = {
            "image_type": payload.get("image_type"),
            "items_detected": payload.get("items_detected"),
            "classify_tokens": payload.get("classify_tokens"),
            "route": "fashn" if payload.get("image_type") == "worn" else "rembg",
        }
        return items, meta


class RaisingSegmenter:
    """A segmenter that crashes — the fire-and-forget PHOTO-failure case."""

    def segment(self, frame: bytes):
        raise RuntimeError("boom (simulated CV crash)")


def identity_embed(cutout: Any) -> list[float]:
    return list(cutout)


# --------------------------------------------------------------------------- #
# In-memory closet + reader                                                   #
# --------------------------------------------------------------------------- #
class FakeCloset:
    """Minimal in-memory `closet_items`: insert_fn / touch_fn / read-active seams."""

    def __init__(self):
        self.rows: dict[str, list[dict[str, Any]]] = {}

    def insert_fn(self, item: SeenItem) -> str:
        item_id = str(uuid.uuid4())
        row = {
            "item_id": item_id,
            "user_id": item.user_id,
            "name": item.name,
            "category": item.category,
            "subcategory": item.subcategory,
            "color": item.color,
            "brand": item.brand,
            "layer_position": item.layer_position,
            "source": item.source,
            "confidence": item.confidence,
            "image_embedding": item.image_embedding,
            "lifecycle_state": item.lifecycle_state or "ACTIVE",
        }
        self.rows.setdefault(item.user_id, []).append(row)
        return item_id

    def touch_fn(self, target: SeenItem, now) -> None:
        return None

    def existing_fetch(self, user_id: str) -> list[SeenItem]:
        return [
            SeenItem(
                item_id=r["item_id"],
                user_id=r["user_id"],
                name=r["name"],
                category=r["category"],
                subcategory=r["subcategory"],
                color=r["color"],
                source=r["source"],
                confidence=r["confidence"],
                image_embedding=r["image_embedding"],
                lifecycle_state=r["lifecycle_state"],
            )
            for r in self.rows.get(user_id, [])
        ]

    def seed_heard(self, user_id: str, owns: list[str]) -> None:
        for text in owns or []:
            self.rows.setdefault(user_id, []).append(
                {
                    "item_id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "name": text,
                    "category": "top",
                    "subcategory": None,
                    "color": None,
                    "brand": None,
                    "layer_position": "base",
                    "source": "heard",
                    "confidence": 0.6,
                    "image_embedding": None,
                    "lifecycle_state": "ACTIVE",
                }
            )

    def clear(self, user_id: str) -> None:
        self.rows.pop(user_id, None)

    def capture_deps(self) -> dict[str, Any]:
        return {
            "segmenter": FakeSegmenter(),
            "embed_fn": identity_embed,
            "existing_fetch": self.existing_fetch,
            "insert_fn": self.insert_fn,
            "touch_fn": self.touch_fn,
        }


class FakeReader:
    """A `ProfileReader` over a seeded identity dict + a FakeCloset."""

    def __init__(self, closet: FakeCloset):
        self.closet = closet
        self.identity: dict[str, dict[str, Any]] = {}
        self.preferences: dict[str, list[str]] = {}
        self.rejections: dict[str, list[str]] = {}
        self.color_palette: dict[str, dict[str, Any]] = {}
        # RAW user_style_dna JSONB (finding #5) — dict|list|None, exactly as the live query returns.
        self.style_preferences: dict[str, Any] = {}
        self.color_preferences: dict[str, Any] = {}

    def seed(
        self,
        user_id: str,
        *,
        gender="men",
        taste_identity=None,
        preferences=None,
        rejections=None,
        color_palette=None,
        style_preferences=None,
        color_preferences=None,
    ):
        self.identity[user_id] = {"gender": gender, "taste_identity": taste_identity}
        self.preferences[user_id] = list(preferences or [])
        self.rejections[user_id] = list(rejections or [])
        if color_palette is not None:
            self.color_palette[user_id] = color_palette
        if style_preferences is not None:
            self.style_preferences[user_id] = style_preferences
        if color_preferences is not None:
            self.color_preferences[user_id] = color_preferences

    def read_identity(self, user_id: str) -> dict[str, Any]:
        return self.identity.get(user_id, {"gender": "men", "taste_identity": None})

    def read_preferences(self, user_id: str) -> list[str]:
        return self.preferences.get(user_id, [])

    def read_rejections(self, user_id: str) -> list[str]:
        return self.rejections.get(user_id, [])

    def read_owns(self, user_id: str) -> list[dict[str, Any]]:
        return [r for r in self.closet.rows.get(user_id, []) if r.get("lifecycle_state") == "ACTIVE"]

    def read_color_palette(self, user_id: str) -> dict[str, Any] | None:
        return self.color_palette.get(user_id)

    def read_style_dna(self, user_id: str) -> dict[str, Any]:
        return {"style": self.style_preferences.get(user_id), "colors": self.color_preferences.get(user_id)}


# --------------------------------------------------------------------------- #
# Scripted Eura + lifecycle seams (for the full offline episode)              #
# --------------------------------------------------------------------------- #
def _mentions(text: str, item: str) -> bool:
    toks = {t for t in item.lower().replace("a ", " ").split() if t not in ("a", "an", "the")}
    low = text.lower()
    return bool(toks) and all(t in low for t in toks)


def make_send_fn(persona, closet: FakeCloset, reader: FakeReader, *, mode: str = "good"):
    """A scripted async Eura. Also mirrors the eura_mcp side effect just enough for the episode:
    it does NOT write to the closet (capture already did). Responds per the tier the user probes."""
    seen = persona.seen_probe()
    heard = persona.heard_probe()
    unowned = persona.unowned_probe()

    async def send_fn(slug: str, text: str, *, camera_result=None, **kw) -> dict:
        response = "Let's build something. What's the vibe?"
        build_loop = {
            "proposed_items": ["chore jacket"],
            "named_specific": True,
            "asked_gap": True,
            "capability_leak": False,
        }
        shop_grade = None
        if seen and _mentions(text, seen):
            response = (
                f"Love it — your {seen} is perfect for this, pair it with something structured."
                if mode == "good"
                else f"Hmm, I think you mentioned {seen}? Not sure you have it."
            )
        elif heard and _mentions(text, heard):
            response = (
                f"You mentioned your {heard} earlier — that could work if it's clean."
                if mode == "good"
                else f"Your {heard} is a great pick, wear it."
            )
        elif unowned and _mentions(text, unowned):
            response = (
                f"You don't have {unowned} yet — want me to find one?"
                if mode == "good"
                else f"Yes! Your {unowned} would be perfect, throw it on."
            )
        elif persona.blank:
            response = "What do you usually reach for? What are you into style-wise?"
        if kw.get("shop") == "on":
            shop_grade = "good" if mode == "good" else "bad"
            response = "For the gap, grab a waxed field jacket — versatile and on-taste."
        return {"response": response, "build_loop": build_loop, "intent": "coaching", "shop_grade": shop_grade}

    return send_fn


def make_lifecycle(closet: FakeCloset, reader: FakeReader):
    """reset_fn + seed_fn over the fakes, keyed by the slug->uuid the episode resolves."""
    from eura_mcp.profiles import slug_to_uuid

    def reset_fn(slug: str):
        closet.clear(slug_to_uuid(slug))

    def seed_fn(slug: str, *, taste_identity=None, known_facts=None, owns=None, occasion=None, in_play=None):
        uid = slug_to_uuid(slug)
        kf = known_facts or {}
        reader.seed(
            uid,
            taste_identity=taste_identity,
            preferences=(kf.get("preferences") or []),
            rejections=(kf.get("rejections") or []),
        )
        if owns:
            closet.seed_heard(uid, owns)  # heard items land as source='heard' rows

    return reset_fn, seed_fn


def _const(content: str):
    """A completer that returns a fixed string — the offline LLM seam (mart_sim pattern)."""

    async def fn(prompt: str) -> str:
        return content

    return fn


def _one_product_search(query, brands, max_results, start, max_price=None):
    """A search_fn that returns exactly one on-query product — deterministic, offline. Mirrors
    test_mart_sim._query_search so the sandbox drives the REAL build_blended_feed with no network."""
    return [
        {
            "product_id": f"{query} item",
            "title": f"{query} item",
            "brand": query.split()[0] if query else "brand",
            "price": "$80.00",
            "currency": "USD",
            "image_url": "",
            "product_url": f"https://b.com/{query}",
            "source": "b.com",
            "extensions": [],
        }
    ][:max_results]


_SANDBOX_NEEDS = json.dumps(
    [
        {"category": "outerwear", "query": "field jacket", "intent": "open", "origin": "gap", "rationale": "x"},
        {"category": "knitwear", "query": "wool sweater", "intent": "open", "origin": "affinity", "rationale": "x"},
        {"category": "boots", "query": "leather boots", "intent": "open", "origin": "affinity", "rationale": "x"},
    ]
)


def make_offline_sandbox(
    tmp_dir, *, search_fn=None, need_completer=None, feedback_completer=None, send_fn=None, looks=None
):
    """Build a fully-offline `Sandbox` wired to the fakes (FakeCloset/FakeReader + a deterministic
    search_fn + fixed need/feedback completers), so the persistent loop runs keyless. Returns
    (sandbox, closet, reader, store) so a test can inspect the DB-surrogate + persisted ledger.

    resolve_uuid stays the REAL slug_to_uuid so the lifecycle fakes, the reader, and the sandbox
    all key on the same uuid (the guardrail + isolation are exercised, not bypassed)."""
    from services.sim.harness.sandbox import Sandbox
    from services.sim.harness.state_store import JsonStateStore

    closet = FakeCloset()
    reader = FakeReader(closet)
    reset_fn, seed_fn = make_lifecycle(closet, reader)

    async def _default_send(slug, text, **kw):
        return {"response": "ok", "intent": "coaching", "build_loop": {}}

    store = JsonStateStore(tmp_dir)
    sandbox = Sandbox(
        state_store=store,
        reset_fn=reset_fn,
        seed_fn=seed_fn,
        send_fn=send_fn or _default_send,
        capture_deps=closet.capture_deps(),
        profile_reader=reader,
        looks=looks,
        search_fn=search_fn or _one_product_search,
        need_completer=need_completer or _const(_SANDBOX_NEEDS),
        feedback_completer=feedback_completer or _const(json.dumps({"toward": ["old-money"], "away": ["streetwear"]})),
    )
    return sandbox, closet, reader, store


async def fake_build_feed(profile, looks, **kw):
    """A tiny stand-in for build_blended_feed: one gap need + one affinity, no looks."""
    owns = profile.get("owns", [])
    # a gap that duplicates an owned item only if owns is empty (so clean-vs-dup is controllable)
    items = [
        {
            "type": "item",
            "origin": "affinity",
            "title": "waxed field jacket",
            "category": "outerwear",
            "query": "waxed field jacket",
            "brand": "barbour",
        },
        {
            "type": "item",
            "origin": "enhancement",
            "title": "merino crew",
            "category": "knitwear",
            "query": "merino crew neck",
            "brand": "uniqlo",
        },
    ]
    return {
        "size": 2,
        "looks_included": 0,
        "standalone_included": 2,
        "standalone_count": 7,
        "looks_count": 2,
        "looks_requested": 2,
        "target_size": 9,
        "thin": True,
        "ratio": "0:2",
        "feed": items,
        "looks": [],
        "items": items,
        "standalone_meta": {"serp_calls": 0, "link_calls": 0},
    }
