"""Sourcer: Mode A (sidecar / convention / untagged) + Mode B (fake search+fetch, cache round-trip)."""

from __future__ import annotations

import json

from services.sim.harness.personas import build_sim_persona
from services.sim.harness.sourcer import ImageCache, Sourcer, source_local_folder, source_web_item

_PNG = b"\x89PNG\r\n\x1a\n" + b"fake-image-bytes"


def _write_img(folder, name):
    (folder / name).write_bytes(_PNG)


def test_mode_a_convention_tags_from_filename(tmp_path):
    _write_img(tmp_path, "white_sneakers.png")
    _write_img(tmp_path, "denim-jacket.png")
    imgs = source_local_folder(tmp_path, persona_id="marcus")
    tags = {i.origin: i.expected_garments for i in imgs}
    assert tags["local:white_sneakers.png"] == ["white sneakers"]
    assert tags["local:denim-jacket.png"] == ["denim jacket"]
    assert all(i.persona_id == "marcus" for i in imgs)


def test_mode_a_sidecar_overrides_convention(tmp_path):
    _write_img(tmp_path, "img1.png")
    (tmp_path / "manifest.json").write_text(
        json.dumps({"img1.png": {"expected_garments": ["grey hoodie"], "route_hint": "nonworn", "persona": "dev"}}),
        encoding="utf-8",
    )
    (img,) = source_local_folder(tmp_path)
    assert img.expected_garments == ["grey hoodie"]
    assert img.route_hint == "nonworn"
    assert img.persona_id == "dev"


def test_mode_a_untagged_still_runs(tmp_path):
    # a filename that tokenizes to nothing useful still ingests (coverage N/A downstream)
    _write_img(tmp_path, "12345.png")
    (img,) = source_local_folder(tmp_path)
    assert img.expected_garments == []  # no tags -> coverage reads N/A, other axes still grade
    assert img.image_bytes == _PNG


def test_mode_b_searches_fetches_and_caches(tmp_path):
    calls = {"search": 0, "fetch": 0}

    def search_fn(query, *, engine, max_results=8):
        calls["search"] += 1
        return [{"image_url": f"https://serpapi.com/{query}.jpg"}]

    def fetch_fn(url):
        calls["fetch"] += 1
        return _PNG

    cache = ImageCache(tmp_path)
    img = source_web_item("white sneakers", "worn", search_fn=search_fn, fetch_fn=fetch_fn, cache=cache)
    assert img is not None and img.expected_garments == ["white sneakers"]
    assert img.origin.startswith("serpapi:")
    # replay: second call hits the cache, no new search/fetch
    img2 = source_web_item("white sneakers", "worn", search_fn=search_fn, fetch_fn=fetch_fn, cache=cache)
    assert img2 is not None and img2.sha == img.sha
    assert calls == {"search": 1, "fetch": 1}


def test_mode_b_demotes_gstatic_and_skips_unfetchable(tmp_path):
    def search_fn(query, *, engine, max_results=8):
        return [{"image_url": "https://gstatic.com/dead.jpg"}, {"image_url": "https://serpapi.com/ok.jpg"}]

    def fetch_fn(url):
        if "gstatic" in url:
            raise OSError("403")
        return _PNG

    img = source_web_item("denim jacket", "worn", search_fn=search_fn, fetch_fn=fetch_fn, cache=None)
    assert img is not None and "serpapi.com/ok.jpg" in img.origin


def test_mode_b_returns_none_and_records_miss_on_no_candidates(tmp_path):
    sourcer = Sourcer(
        cache_dir=tmp_path,
        search_fn=lambda q, *, engine, max_results=8: [],
        fetch_fn=lambda url: _PNG,
    )
    persona = build_sim_persona("marcus")
    imgs = sourcer.source_persona_web(persona)
    assert imgs == []
    assert len(sourcer.misses) == len(persona.manifest)


def test_mode_b_search_error_is_a_miss_not_a_crash():
    # e.g. SearchService.search_images not wired yet on the worn route -> degrade to a miss.
    def boom_search(query, *, engine, max_results=8):
        raise AttributeError("SearchService has no attribute 'search_images'")

    img = source_web_item("white tee", "worn", search_fn=boom_search, fetch_fn=lambda u: _PNG, cache=None)
    assert img is None  # the batch keeps going instead of crashing


def test_mode_b_engine_routing_by_hint(tmp_path):
    engines = []

    def search_fn(query, *, engine, max_results=8):
        engines.append((engine, query))
        return [{"image_url": "https://serpapi.com/x.jpg"}]

    source_web_item("white tee", "worn", search_fn=search_fn, fetch_fn=lambda u: _PNG, cache=None)
    source_web_item("white tee", "nonworn", search_fn=search_fn, fetch_fn=lambda u: _PNG, cache=None)
    assert engines[0][0] == "google_images" and "man wearing" in engines[0][1]  # worn -> on-body query
    assert engines[1][0] == "google_shopping"  # nonworn -> product thumbnail


# --------------------------------------------------------------------------- #
# default_search_fn live wiring (regression: stale import + unwired google_images)
# --------------------------------------------------------------------------- #
class _FakeSvcShoppingOnly:
    """A SearchService stand-in with search_products but NO search_images (the current state)."""

    def __init__(self, *a, **k):
        pass

    def search_products(self, query, max_results=8, **k):
        return [{"title": f"{query} product", "image_url": "https://serpapi/x.jpg", "brand": "b"}][:max_results]


class _FakeSvcWithImages(_FakeSvcShoppingOnly):
    def search_images(self, query, max_results=8, **k):
        return ["https://img/1.jpg", {"image_url": "https://img/2.jpg"}][:max_results]


def test_default_search_fn_imports_real_module_and_maps_shopping(monkeypatch):
    # regression: the import was `services.search.search_service` (nonexistent) -> ModuleNotFoundError.
    import services.mart.search_service as ss
    from services.sim.harness.sourcer import default_search_fn

    monkeypatch.setattr(ss, "SearchService", _FakeSvcShoppingOnly)
    fn = default_search_fn()  # must not raise ImportError
    out = fn("denim jacket", engine="google_shopping", max_results=3)
    assert out and out[0]["image_url"] == "https://serpapi/x.jpg"


def test_default_search_fn_google_images_degrades_cleanly_when_unwired(monkeypatch):
    # regression: unwired google_images called a missing method -> AttributeError; now a clean miss.
    import services.mart.search_service as ss
    from services.sim.harness.sourcer import default_search_fn

    monkeypatch.setattr(ss, "SearchService", _FakeSvcShoppingOnly)
    fn = default_search_fn()
    assert fn("man wearing tee", engine="google_images", max_results=3) == []  # [] not a crash


def test_default_search_fn_uses_search_images_when_present(monkeypatch):
    import services.mart.search_service as ss
    from services.sim.harness.sourcer import default_search_fn

    monkeypatch.setattr(ss, "SearchService", _FakeSvcWithImages)
    fn = default_search_fn()
    out = fn("man wearing tee", engine="google_images", max_results=2)
    assert [o["image_url"] for o in out] == ["https://img/1.jpg", "https://img/2.jpg"]
