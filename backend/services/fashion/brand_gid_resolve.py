"""brand_gid_resolve — which brands Catalog can actually reach, resolved from Catalog
itself instead of from a probe file nobody can reproduce.

WHY THIS EXISTS (2026-08-12):
A brand row is reachable on the Catalog path only if it carries `shopify_gid`; the router
skips a GID-less row silently, with no warning and no counter. That silence is what the BGX
expansion measured the hard way — 30 founder-approved brands landed, every one of them
GID-less, and two verification drops came back byte-identical. The rows were present and
unreachable at the same time, and nothing in the system said so.

The ~29 GIDs already in the graph came from a one-off sweep (#540) whose output file,
`probes/shopify_catalog/brand_shop_gids.json`, is not in the repo and never was. So there was
no way to add a GID, and no way to check whether an existing one had gone stale. This module is
both: a resolver, and an audit of the rows we already trust.

THE MECHANISM — measured, not assumed. A Catalog search result carries the seller's shop GID
directly: `variants[].seller.id` is `gid://shopify/Shop/<numeric>`, next to `seller.url` (the
public storefront) and `seller.name`. So resolution is the search path we already own, queried
unfiltered. No new API, no partner relationship, no credential we do not already hold. The
control: this returns gid://shopify/Shop/701922 for Taylor Stitch, which is the value the graph
has carried since #540, arrived at independently.

THREE RULES THE MATCHER MUST KEEP, each of which cost a wrong answer to learn:

  1. MATCH ON DOMAIN, NEVER ON SELLER NAME. The catalog is full of multi-brand retailers. A
     search for "Autry sneakers" returns asphaltgold.com, eleganza.nl, footdistrict.com — all
     genuinely selling Autry, none of them Autry. Name matching would stamp a RETAILER's GID
     onto a brand row and gate tier 1 to the wrong shop. That fails silently and reads as
     coverage, which is the worst shape a defect can take here.

  2. REGISTRABLE DOMAIN (eTLD+1), NOT EXACT HOST. Vuori sells from checkout.vuoriclothing.com
     and Kotn from shop.kotn.com. Exact-host matching reported both as unreachable — it
     under-counts first-party stores by exactly those that put checkout on a subdomain. It must
     not loosen further: substring matching would match billyreid.com inside an Oak Street
     result set.

  3. A MISMATCH IS REPORTED, NEVER STAMPED. Anything that is not a clean domain match lands in
     the report as a candidate for a human to look at. `--write` cannot apply one.

THE MATCH IS ONLY AS GOOD AS THE ROW'S `url`. An unverified or wrong url produces a confident
false negative — the brand looks off-Catalog when we looked in the wrong place. Rows with no url
are reported as `no_url` rather than counted as failures, because they are a different problem.

THE DOMAIN RULE PROVES OWNERSHIP, NOT INVENTORY TYPE. This is a real limit of the method and it
is NOT fixable by matching harder. `reworked.carhartt.com` is genuinely Carhartt's own domain and
matches the rule perfectly — and it sells upcycled secondhand goods. The same shape covers outlet
stores, archive shops and brand-operated resale (`resale.arcteryx.com`, `secondhand.levi.com`).
A resolver working on domains alone cannot tell any of them from a brand's main store, so a clean
match is evidence about WHO runs the shop and says nothing about WHAT is in it. That judgment is
what `seller_class` encodes, and it stays a human pass: serving someone reworked Carhartt when
they asked for Carhartt is a merchandising decision, and it must not happen by default because a
domain matched (Marcus's ruling, board 42).

WHAT THIS WRITES: `shopify_gid` and `retrievable_via` on a resolved row, plus `url` in the
separate `apply_urls` pass. `seller_class` is written ONLY for a slug a human names in
`--exclude`, and only ever as `excluded` — it is never inferred, never derived from the seller
name, and no resolution result can produce it. That is the whole point of the ownership /
inventory-type limit above: the tool can tell you a shop belongs to the brand, and only a person
can tell you it is the brand's resale channel. `retrievable_via` is written for honesty; be aware
it is currently read nowhere in the codebase (defined at retrieval/router.py
FIELD_RETRIEVABLE_VIA and never consumed), so it is a label, not the unlock.

A GID IS NECESSARY, NOT SUFFICIENT. Gates that sit above it: the router short-circuits any
`accessories` need to SerpAPI BEFORE resolving GIDs at all, so an accessories-only brand is
inert whatever this writes; `seller_class=excluded` skips a row; and the `none` gate-mode
categories (polos, sandals, joggers, loungewear) do not steer.

CURATED-DATA GUARD: `--write` modifies brand_graph.jsonl. Commit it only from a
`brand-graph-update-*` branch (see the root CLAUDE.md); data travels alone.

CLI:
  cd backend && python -m services.fashion.brand_gid_resolve                    # dry-run, all rows
  cd backend && python -m services.fashion.brand_gid_resolve --only veja,autry  # subset
  cd backend && python -m services.fashion.brand_gid_resolve --write --slugs a,b
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_DATA = Path(__file__).resolve().parent / "data"
_GRAPH = _DATA / "brand_graph.jsonl"
_REPORT = Path(__file__).resolve().parents[2] / "probes" / "shopify_catalog" / "brand_gid_report.json"

FIELD_GID = "shopify_gid"
FIELD_RETRIEVABLE = "retrievable_via"
FIELD_SELLER_CLASS = "seller_class"
#: The one seller_class value this tool ever writes, and only when a human names the slug.
SELLER_CLASS_EXCLUDED = "excluded"

#: Statuses a row can land in. `changed` is the one that matters most on a re-run: it means a
#: GID we have been routing on no longer matches what Catalog returns for that storefront.
STATUS_VERIFIED = "verified"  # existing GID confirmed by Catalog
STATUS_CHANGED = "changed"  # existing GID differs from what Catalog returns — STALE
STATUS_NEW = "new"  # no GID before, resolved one now
STATUS_UNRESOLVED = "unresolved"  # no GID, and no domain match found
STATUS_UNVERIFIED = "unverified"  # HAS a GID, but no hit this run — cannot confirm, do not remove
STATUS_NO_URL = "no_url"  # row has no url; nothing to domain-match against
STATUS_BY_DESIGN = "no_url_by_design"  # url-less on purpose — a settled answer, not a worklist item

#: Rows that are CORRECTLY url-less and must stay that way (Marcus's ruling, board 39). Neither is
#: a standalone storefront — one is an Amazon private label, the other a Target house brand — so
#: neither can ever carry a first-party shop GID and SerpAPI is the permanent, right answer for
#: both. They are named here rather than in the graph because this pass is authorised to write
#: `url` and nothing else; the marker lives in the tool so a future sweep reports them as SETTLED
#: instead of re-proposing a domain for them every time. Adding a field to the curated rows would
#: say the same thing more durably and needs its own ruling.
URL_LESS_BY_DESIGN: frozenset[str] = frozenset({"amazon_essentials", "target_goodfellow"})

#: Applyable by `--write`. `changed` is included but a human must name the slug explicitly.
WRITABLE = (STATUS_NEW, STATUS_CHANGED)

# Two-part public suffixes we actually encounter (uk/au/nz style). Not a full PSL — a full list
# is a dependency, and being wrong here only costs a reported candidate a human then reads.
_TWO_PART_SUFFIX = {"co", "com", "org", "net", "ac", "gov"}


def host_of(url: str) -> str:
    """The lowercase netloc of a url, `www.` stripped. '' when unparseable."""
    host = urlparse((url or "").strip()).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def registrable(host: str) -> str:
    """eTLD+1 for the host — the unit a first-party storefront is identified by.

    shop.kotn.com and kotn.com are the same brand; kotn.com and heelboy.com are not. See rule 2
    in the module docstring for why this is neither exact-host nor substring."""
    parts = [p for p in (host or "").split(".") if p]
    if len(parts) < 3:
        return ".".join(parts)
    if parts[-2] in _TWO_PART_SUFFIX and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def same_site(a: str, b: str) -> bool:
    """Do two urls belong to the same registrable domain? False if either is empty — an
    unknown never matches, so a row with no url cannot be stamped by accident."""
    ra, rb = registrable(host_of(a)), registrable(host_of(b))
    return bool(ra) and ra == rb


def queries_for(row: dict[str, Any], max_queries: int = 3) -> list[str]:
    """Search strings to try for a brand, cheapest-signal first.

    More than one on purpose: a single query is a WEAK NEGATIVE. A brand can be in the catalog
    and simply not surface for "<name> <category>", so a one-query miss was over-reported as
    "not on Shopify" in the scoping probe. Each query costs one paced call and stops the moment
    the domain matches."""
    name = str(row.get("full_name") or row.get("brand") or "").replace("_", " ").strip()
    cats = [str(c).replace("_", " ") for c in (row.get("best_categories") or []) if str(c).strip()]
    out = [f"{name} {c}" for c in cats[: max(0, max_queries - 1)]]
    out.append(name)  # bare name last — broadest, and the fallback when categories are thin
    return [q for q in dict.fromkeys(q.strip() for q in out) if q][:max_queries]


def _sellers(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every distinct seller across a product list, in result order."""
    out, seen = [], set()
    for product in products or []:
        for variant in product.get("variants") or []:
            seller = variant.get("seller") or {}
            gid = str(seller.get("id") or "").strip()
            if gid and gid not in seen:
                seen.add(gid)
                out.append(seller)
    return out


def resolve_row(
    row: dict[str, Any],
    search: Callable[..., list[dict[str, Any]]],
    *,
    max_queries: int = 3,
) -> dict[str, Any]:
    """Resolve ONE brand row to a shop GID. Never raises for a search failure — an error is a
    reported outcome, because one brand's 429 must not abort a 138-row sweep."""
    slug = str(row.get("brand", "")).strip()
    existing = str(row.get(FIELD_GID) or "").strip()
    url = str(row.get("url") or "").strip()
    result: dict[str, Any] = {
        "brand": slug,
        "url": url,
        "existing_gid": existing,
        "gid": "",
        "seller_name": "",
        "seller_url": "",
        "candidates": [],
        "queries_run": 0,
        "error": "",
    }

    if not url:
        result["status"] = STATUS_BY_DESIGN if slug.strip().lower() in URL_LESS_BY_DESIGN else STATUS_NO_URL
        return result

    candidates: dict[str, dict[str, str]] = {}
    for query in queries_for(row, max_queries):
        try:
            products = search(query, limit=10)
        except Exception as e:  # transport/protocol — report it, keep sweeping
            result["error"] = f"{type(e).__name__}: {e}"[:200]
            break
        result["queries_run"] += 1
        for seller in _sellers(products):
            seller_url = str(seller.get("url") or "").strip()
            if same_site(seller_url, url):
                result.update(
                    {"gid": str(seller["id"]), "seller_name": str(seller.get("name") or ""), "seller_url": seller_url}
                )
                break
            host = host_of(seller_url)
            if host and host not in candidates:
                candidates[host] = {"gid": str(seller.get("id")), "name": str(seller.get("name") or "")}
        if result["gid"]:
            break

    # Rule 3: a non-matching seller is reported for a human, never stamped.
    result["candidates"] = [{"host": h, **v} for h, v in list(candidates.items())[:5]]

    if result["gid"]:
        if not existing:
            result["status"] = STATUS_NEW
        elif existing == result["gid"]:
            result["status"] = STATUS_VERIFIED
        else:
            result["status"] = STATUS_CHANGED
    else:
        result["status"] = STATUS_UNVERIFIED if existing else STATUS_UNRESOLVED
    return result


# --- file-level operations ------------------------------------------------------


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")


def _backup(path: Path) -> None:
    if path.exists():
        path.with_suffix(path.suffix + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def _default_search() -> Callable[..., list[dict[str, Any]]]:
    from services.mart.retrieval.catalog_client import CatalogClient

    client = CatalogClient()
    if not client.configured:
        raise RuntimeError("SHOPIFY_CATALOG_CLIENT_ID/SECRET not set — cannot reach Catalog")
    return client.search


def resolve_graph(
    graph_path: str | Path = _GRAPH,
    *,
    search: Callable[..., list[dict[str, Any]]] | None = None,
    only: list[str] | None = None,
    max_queries: int = 3,
    on_row: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Dry-run sweep: resolve every row (or `only`), touching nothing. Returns the report."""
    search = search or _default_search()
    rows = _read_jsonl(Path(graph_path))
    if only:
        wanted = {s.strip().lower() for s in only}
        rows = [r for r in rows if str(r.get("brand", "")).strip().lower() in wanted]

    results = []
    for row in rows:
        res = resolve_row(row, search, max_queries=max_queries)
        results.append(res)
        if on_row:
            on_row(res)

    by_status: dict[str, list[str]] = {}
    for res in results:
        by_status.setdefault(res["status"], []).append(res["brand"])
    return {
        "n_rows": len(results),
        "counts": {k: len(v) for k, v in sorted(by_status.items())},
        "by_status": by_status,
        "results": results,
    }


def apply_urls(
    urls: dict[str, str],
    *,
    graph_path: str | Path = _GRAPH,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Write `url` on the named rows, and ONLY that field (board 39 step 2).

    Refuses, rather than writes, three ways: a slug that is not in the graph, a slug that is
    URL_LESS_BY_DESIGN, and a row that already has a non-empty url (unless `force`). The last one
    matters most — this pass exists to fill BLANKS, and silently rewriting a url somebody curated
    by hand is exactly the class of thing the curated-data guard exists to prevent."""
    graph_path = Path(graph_path)
    records = _read_jsonl(graph_path)
    index = {str(r.get("brand", "")).strip().lower(): i for i, r in enumerate(records)}

    applied, refused = [], []
    for slug, url in urls.items():
        key = slug.strip().lower()
        if key in URL_LESS_BY_DESIGN:
            refused.append(f"{key} (url-less by design)")
        elif key not in index:
            refused.append(f"{key} (not in the graph)")
        elif not str(url or "").strip():
            refused.append(f"{key} (empty url)")
        elif str(records[index[key]].get("url") or "").strip() and not force:
            refused.append(f"{key} (already has a url — pass force to overwrite)")
        else:
            applied.append((key, url.strip()))

    if applied and not dry_run:
        for key, url in applied:
            records[index[key]]["url"] = url
        _backup(graph_path)
        _write_jsonl(graph_path, records)

    return {
        "applied": [{"brand": s, "url": u} for s, u in applied],
        "refused": refused,
        "dry_run": dry_run,
        "counts": {"applied": len(applied), "refused": len(refused)},
    }


def _with_gid(rec: dict[str, Any], gid: str, seller_class: str = "") -> dict[str, Any]:
    """`rec` with shopify_gid (and optionally seller_class) set, positioned where the file
    already puts them — immediately after `retrievable_via`, ahead of the curated content.

    A plain assignment appends them after `provenance` instead, because the keys do not exist
    on a row that has never been resolved. The graph is human-vouched and human-read; a
    routing field landing in a different place on 21 rows than on the 29 that already have it
    makes the file harder to scan for exactly the people whose job is to scan it."""
    if FIELD_GID in rec:
        rec[FIELD_GID] = gid
        if seller_class:
            rec[FIELD_SELLER_CLASS] = seller_class
        return rec
    out: dict[str, Any] = {}
    for key, value in rec.items():
        out[key] = value
        if key == FIELD_RETRIEVABLE:
            out[FIELD_GID] = gid
            if seller_class:
                out[FIELD_SELLER_CLASS] = seller_class
    if FIELD_GID not in out:  # no retrievable_via on the row — fall back to appending
        out[FIELD_GID] = gid
        if seller_class:
            out[FIELD_SELLER_CLASS] = seller_class
    return out


def apply_resolutions(
    report: dict[str, Any],
    slugs: list[str],
    *,
    graph_path: str | Path = _GRAPH,
    dry_run: bool = False,
    exclude: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Write `shopify_gid` + `retrievable_via` for the named slugs, and ONLY those two fields —
    plus `seller_class` on any slug named in `exclude`.

    A slug is applyable only if its report status is new/changed — i.e. Catalog returned a GID
    whose registrable domain matched the row's own url. Anything else is refused by name, so a
    typo in the confirm list fails loudly instead of stamping the wrong row.

    `exclude` is the human judgment the domain rule cannot make (see the module docstring): the
    row is RECORDED — the GID is real and auditable — and never routed, because the shop sells
    the brand's secondhand, reworked or outlet inventory rather than its main line. It is only
    ever passed explicitly. Nothing infers it, and a slug in `exclude` that is not also in
    `slugs` is refused rather than quietly ignored, so a confirm list cannot half-apply."""
    graph_path = Path(graph_path)
    index = {r["brand"]: r for r in report.get("results", [])}
    applied, refused = [], []

    excluded = {s.strip().lower() for s in exclude}
    for key in sorted(excluded - {s.strip().lower() for s in slugs}):
        refused.append(f"{key} (in exclude but not in slugs — name it in both or neither)")

    for slug in slugs:
        key = slug.strip().lower()
        res = index.get(key)
        if res is None:
            refused.append(f"{key} (not in report)")
        elif res["status"] not in WRITABLE:
            refused.append(f"{key} (status {res['status']}, not applyable)")
        elif not res.get("gid"):
            refused.append(f"{key} (no gid)")
        else:
            applied.append((key, res["gid"], res["status"]))

    if applied and not dry_run:
        records = _read_jsonl(graph_path)
        wanted = {slug: gid for slug, gid, _ in applied}
        touched = 0
        for i, rec in enumerate(records):
            key = str(rec.get("brand", "")).strip().lower()
            gid = wanted.get(key)
            if gid:
                rec[FIELD_RETRIEVABLE] = "shopify"
                records[i] = _with_gid(rec, gid, SELLER_CLASS_EXCLUDED if key in excluded else "")
                touched += 1
        if touched != len(applied):
            raise RuntimeError(f"expected to touch {len(applied)} rows, touched {touched} — refusing to write")
        _backup(graph_path)
        _write_jsonl(graph_path, records)

    return {
        "applied": [{"brand": s, "gid": g, "was": st} for s, g, st in applied],
        "refused": refused,
        "dry_run": dry_run,
        "counts": {"applied": len(applied), "refused": len(refused)},
    }


# --- CLI ------------------------------------------------------------------------


def _arg(flag: str, argv: list[str]) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv and argv.index(flag) + 1 < len(argv) else None


def _print_report(report: dict[str, Any]) -> None:
    print(f"\nbrand_gid_resolve -- {report['n_rows']} rows")
    for status, n in report["counts"].items():
        print(f"  {status:12} {n}")
    for status in (STATUS_CHANGED, STATUS_NEW, STATUS_UNVERIFIED, STATUS_UNRESOLVED, STATUS_NO_URL):
        slugs = report["by_status"].get(status) or []
        if not slugs:
            continue
        print(f"\n{status.upper()} ({len(slugs)}):")
        for res in report["results"]:
            if res["status"] != status:
                continue
            if status == STATUS_CHANGED:
                print(f"  {res['brand']:24} had {res['existing_gid']} -> catalog says {res['gid']}")
            elif status == STATUS_NEW:
                print(f"  {res['brand']:24} {res['gid']:32} ({res['seller_name']})")
            else:
                cands = ", ".join(c["host"] for c in res["candidates"][:3]) or "-"
                err = f" ERR={res['error']}" if res["error"] else ""
                print(f"  {res['brand']:24} url={res['url'] or '-':38} saw: {cands}{err}")


def main() -> None:
    argv = sys.argv[1:]
    report_path = Path(_arg("--report", argv) or _REPORT)

    if "--write-urls" in argv:
        src = _arg("--write-urls", argv)
        if not src or not Path(src).exists():
            print("usage: --write-urls PATH.json   # {slug: url}")
            sys.exit(2)
        res = apply_urls(json.loads(Path(src).read_text(encoding="utf-8")), dry_run="--dry-run" in argv)
        tag = "(dry-run) " if res["dry_run"] else ""
        print(f"{tag}urls -- applied {res['counts']['applied']} | refused {res['counts']['refused']}")
        for row in res["applied"]:
            print(f"  + {row['brand']:20} {row['url']}")
        for row in res["refused"]:
            print(f"  ! {row}")
        sys.exit(1 if res["refused"] else 0)

    if "--write" in argv:
        raw = _arg("--slugs", argv)
        if not raw:
            print("usage: --write --slugs slug1,slug2 [--exclude slug] [--report PATH] [--dry-run]")
            sys.exit(2)
        if not report_path.exists():
            print(f"no report at {report_path} — run the dry-run first")
            sys.exit(2)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        excl = tuple((_arg("--exclude", argv) or "").split(",")) if _arg("--exclude", argv) else ()
        res = apply_resolutions(report, raw.split(","), dry_run="--dry-run" in argv, exclude=excl)
        tag = "(dry-run) " if res["dry_run"] else ""
        print(f"{tag}apply -- applied {res['counts']['applied']} | refused {res['counts']['refused']}")
        for row in res["applied"]:
            print(f"  + {row['brand']:24} {row['gid']} ({row['was']})")
        for row in res["refused"]:
            print(f"  ! {row}")
        sys.exit(1 if res["refused"] else 0)

    only = (_arg("--only", argv) or "").split(",") if _arg("--only", argv) else None
    max_queries = int(_arg("--queries", argv) or 3)
    report = resolve_graph(
        only=only,
        max_queries=max_queries,
        on_row=lambda r: print(f"  {r['status']:12} {r['brand']}", flush=True),
    )
    _print_report(report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nreport -> {report_path}")


if __name__ == "__main__":
    main()
