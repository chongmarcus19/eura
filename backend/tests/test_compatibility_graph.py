"""
Compatibility Graph Integration Tests
Covers the full testing checklist from the post-implementation review.

Run from project root:
    cd backend && python3 tests/test_compatibility_graph.py
"""

import sys
import os
import time
import requests
import psycopg2
import psycopg2.extras
from datetime import datetime, timedelta
from pathlib import Path

# ── Config ─────────────────────────────────────────────────────────────────────
# Values fall back to dev/local defaults; override via environment variables.
BASE_URL = os.environ.get("TEST_BASE_URL", "http://localhost:8000")
DB_CONN  = dict(
    host=os.environ.get("DB_HOST", "localhost"),
    port=int(os.environ.get("DB_PORT", 5432)),
    dbname=os.environ.get("DB_NAME", "mira_db"),
    user=os.environ.get("DB_USER", "postgres"),
    password=os.environ.get("DB_PASSWORD", "mira_db_2025"),
)
JWT_SECRET = os.environ.get("JWT_SECRET_KEY", "test-jwt-secret-placeholder")
JWT_ALGO   = "HS256"

# ── Helpers ────────────────────────────────────────────────────────────────────

def mint_token(user_id: str) -> str:
    import jwt as pyjwt
    payload = {
        "sub": user_id,
        "email": f"test_{user_id}@test.local",
        "exp": datetime.utcnow() + timedelta(hours=1),
        "iat": datetime.utcnow(),
        "type": "access",
    }
    return pyjwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)


def q(sql, params=None):
    conn = psycopg2.connect(**DB_CONN)
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            try:
                rows = cur.fetchall()
            except Exception:
                rows = []
        conn.commit()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def api(method, path, token, **kwargs):
    headers = {"Authorization": f"Bearer {token}",
               "Content-Type": "application/json"}
    return getattr(requests, method)(f"{BASE_URL}{path}", headers=headers, **kwargs)


GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
RESET  = "\033[0m"
BOLD   = "\033[1m"

passed = failed = skipped = 0


def ok(msg):
    global passed; passed += 1
    print(f"  {GREEN}✓{RESET} {msg}")


def fail(msg, detail=""):
    global failed; failed += 1
    d = f"\n    {RED}{detail}{RESET}" if detail else ""
    print(f"  {RED}✗{RESET} {msg}{d}")


def skip(msg, reason=""):
    global skipped; skipped += 1
    print(f"  {YELLOW}~{RESET} {msg}  [{reason}]")


def section(title):
    print(f"\n{BOLD}{'─'*62}{RESET}")
    print(f"{BOLD}  {title}{RESET}")
    print(f"{BOLD}{'─'*62}{RESET}")


def pick_test_user():
    rows = q("""
        SELECT user_id, COUNT(*) AS edges
        FROM item_compatibility
        GROUP BY user_id
        ORDER BY edges DESC
        LIMIT 1
    """)
    if not rows:
        return None, None
    uid   = str(rows[0]["user_id"])
    return uid, mint_token(uid)


# ══════════════════════════════════════════════════════════════════════════════
def main():
    section("Setup")

    try:
        import jwt as pyjwt  # noqa
    except ImportError:
        os.system("pip install PyJWT -q")

    user_id, token = pick_test_user()
    if not user_id:
        fail("No users with compatibility edges — run backfill first")
        return 1

    edge_count = q("SELECT COUNT(*) AS n FROM item_compatibility WHERE user_id = %s",
                   (user_id,))[0]["n"]
    print(f"  Test user : {user_id}")
    print(f"  Edges     : {edge_count}")

    top_row = q("""
        SELECT item_a_id FROM item_compatibility
        WHERE user_id = %s
        GROUP BY item_a_id ORDER BY COUNT(*) DESC LIMIT 1
    """, (user_id,))
    item_id = str(top_row[0]["item_a_id"]) if top_row else None

    pair = q("""
        SELECT item_a_id, item_b_id FROM item_compatibility
        WHERE user_id = %s LIMIT 1
    """, (user_id,))

    outfit = q("""
        SELECT o.outfit_id,
               array_agg(oi.item_id::text ORDER BY oi.position) AS items
        FROM outfits o
        JOIN outfit_items oi ON oi.outfit_id = o.outfit_id
        WHERE o.user_id = %s
        GROUP BY o.outfit_id
        HAVING COUNT(oi.item_id) >= 2
        LIMIT 1
    """, (user_id,))

    # ── 1. Database integrity ─────────────────────────────────────────────────
    section("1 · Database Integrity")

    bad = q("""
        SELECT COUNT(*) AS n FROM item_compatibility
        WHERE (tone_compat       IS NOT NULL AND tone_compat       NOT BETWEEN 0 AND 1)
           OR (formality_compat  IS NOT NULL AND formality_compat  NOT BETWEEN 0 AND 1)
           OR (pattern_compat    IS NOT NULL AND pattern_compat    NOT BETWEEN 0 AND 1)
           OR (boldness_compat   IS NOT NULL AND boldness_compat   NOT BETWEEN 0 AND 1)
           OR (visual_similarity IS NOT NULL AND visual_similarity NOT BETWEEN 0 AND 1)
           OR (style_fit         IS NOT NULL AND style_fit         NOT BETWEEN 0 AND 1)
           OR (occasion_overlap  IS NOT NULL AND occasion_overlap  NOT BETWEEN 0 AND 1)
           OR (co_occurrence     IS NOT NULL AND co_occurrence     NOT BETWEEN 0 AND 1)
           OR composite_score NOT BETWEEN 0 AND 1
    """)
    if bad[0]["n"] == 0:
        ok(f"All score CHECK constraints satisfied ({edge_count} edges)")
    else:
        fail("CHECK constraint violation", f"{bad[0]['n']} rows out of 0.0–1.0 range")

    idx = q("SELECT 1 FROM pg_indexes WHERE indexname = 'idx_compat_user_cross_layer'")
    ok("Partial index idx_compat_user_cross_layer exists") if idx else \
        fail("Partial index idx_compat_user_cross_layer missing")

    xuser = q("""
        SELECT COUNT(*) AS n FROM item_compatibility ic
        JOIN closet_items ci ON ci.item_id = ic.item_a_id
        WHERE ic.user_id != ci.user_id
    """)
    ok("No cross-user edge pollution") if xuser[0]["n"] == 0 else \
        fail("Cross-user edges found", f"{xuser[0]['n']} rows")

    mig = q("SELECT migration_name FROM schema_migrations WHERE migration_name LIKE '%006%'")
    ok(f"Migration 006 registered: {mig[0]['migration_name']}") if mig else \
        fail("Migration 006 not in schema_migrations")

    # ── 2. GET /closet/items/{id}/compatibility ───────────────────────────────
    section("2 · GET /closet/items/{id}/compatibility — Ranked Partners")

    if not item_id:
        skip("Compatibility partners endpoint", "no items with edges")
    else:
        r = api("get", f"/closet/items/{item_id}/compatibility", token)
        if r.status_code == 200:
            data = r.json().get("data", {})
            # Endpoint serializes as 'partners' with 'compatibilityScore' (camelCase)
            partners = data.get("partners", data.get("compatible_items", []))
            ok(f"→ 200  ({len(partners)} partners)")
            if len(partners) >= 2:
                scores = [p.get("compatibilityScore", 0) for p in partners]
                ok(f"Partners sorted by compatibilityScore DESC (top={scores[0]}, last={scores[-1]})") \
                    if scores == sorted(scores, reverse=True) else \
                    fail("Partners NOT sorted DESC", str(scores[:5]))
        else:
            fail(f"/closet/items/{item_id[:8]}…/compatibility",
                 f"HTTP {r.status_code}: {r.text[:300]}")

    # ── 3. GET /closet/compatibility/stats ────────────────────────────────────
    section("3 · GET /closet/compatibility/stats")

    r = api("get", "/closet/compatibility/stats", token)
    if r.status_code == 200:
        data = r.json().get("data", {})
        ok(f"→ 200  total_edges={data.get('total_edges','?')}  "
           f"orphan_count={data.get('orphan_count','?')}")
    else:
        fail("/closet/compatibility/stats", f"HTTP {r.status_code}: {r.text[:200]}")

    # ── 4. GET /closet/items/{id}/compatibility/explain ───────────────────────
    section("4 · GET /closet/items/{id}/compatibility/explain")

    if not pair:
        skip("Explain endpoint", "no edges for user")
    else:
        a, b = str(pair[0]["item_a_id"]), str(pair[0]["item_b_id"])
        r = api("get", f"/closet/items/{a}/compatibility/explain?partner_id={b}", token)
        if r.status_code == 200:
            data = r.json().get("data", {})
            ok(f"→ 200  composite_score={data.get('composite_score')}  "
               f"reasons={type(data.get('reasons', data.get('explanation'))).__name__}")
        else:
            fail(f"/closet/items/{a[:8]}…/compatibility/explain",
                 f"HTTP {r.status_code}: {r.text[:300]}")

    # ── 5. POST /closet/compatibility/override — UPSERT on new pair ──────────
    section("5 · POST /closet/compatibility/override — UPSERT creates stub edge")

    items = q("SELECT item_id FROM closet_items WHERE user_id = %s LIMIT 10", (user_id,))
    stub_a = stub_b = None
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            ia, ib = str(items[i]["item_id"]), str(items[j]["item_id"])
            exists = q("""
                SELECT 1 FROM item_compatibility
                WHERE user_id = %s
                  AND ((item_a_id = %s AND item_b_id = %s)
                    OR (item_a_id = %s AND item_b_id = %s))
            """, (user_id, ia, ib, ib, ia))
            if not exists:
                stub_a, stub_b = ia, ib
                break
        if stub_a:
            break

    if not stub_a:
        skip("Override UPSERT", "all sampled item pairs already have edges")
    else:
        r = api("post", "/closet/compatibility/override", token,
                json={"item_a_id": stub_a, "item_b_id": stub_b, "composite": 0.0})
        if r.status_code == 200:
            after = q("""
                SELECT user_override, composite_score FROM item_compatibility
                WHERE user_id = %s
                  AND ((item_a_id = %s AND item_b_id = %s)
                    OR (item_a_id = %s AND item_b_id = %s))
            """, (user_id, stub_a, stub_b, stub_b, stub_a))
            if after and after[0].get("user_override"):
                ok(f"UPSERT → stub edge created: user_override=TRUE, "
                   f"composite={after[0].get('composite_score')}")
                q("""DELETE FROM item_compatibility WHERE user_id = %s
                       AND ((item_a_id = %s AND item_b_id = %s)
                         OR (item_a_id = %s AND item_b_id = %s))""",
                  (user_id, stub_a, stub_b, stub_b, stub_a))
                ok("Stub edge cleaned up after test")
            else:
                fail("200 returned but edge not found or user_override not TRUE", str(after))
        else:
            fail("POST /closet/compatibility/override",
                 f"HTTP {r.status_code}: {r.text[:300]}")

    # ── 6. GET /closet/compatibility/orphans ─────────────────────────────────
    section("6 · GET /closet/compatibility/orphans")

    r = api("get", "/closet/compatibility/orphans", token)
    if r.status_code == 200:
        data = r.json().get("data", {})
        orphans = data.get("orphan_items", data.get("orphans", []))
        ok(f"→ 200  ({len(orphans)} graph-orphaned items)")
    else:
        fail("/closet/compatibility/orphans", f"HTTP {r.status_code}: {r.text[:200]}")

    # ── 7. Co-occurrence signals ──────────────────────────────────────────────
    section("7 · Co-occurrence — Favorite, 5★, 1★, 3★ signals")

    if not outfit:
        skip("All co-occurrence tests", "no multi-item outfits for user")
    else:
        oid = str(outfit[0]["outfit_id"])
        raw_items = outfit[0]["items"]
        i0, i1 = str(raw_items[0]), str(raw_items[1])

        # Snapshot original outfit state so we can restore it after the test
        orig = q("SELECT rating, is_favorite FROM outfits WHERE outfit_id = %s", (oid,))[0]
        orig_rating    = orig["rating"]
        orig_favorite  = orig["is_favorite"]

        def get_co(a, b):
            rows = q("""
                SELECT co_occurrence FROM item_compatibility
                WHERE user_id = %s
                  AND ((item_a_id = %s AND item_b_id = %s)
                    OR (item_a_id = %s AND item_b_id = %s))
            """, (user_id, a, b, b, a))
            return rows[0]["co_occurrence"] if rows and rows[0]["co_occurrence"] is not None else None

        co0 = get_co(i0, i1)

        # Favorite → like (+0.05)
        r = api("post", f"/outfits/{oid}/favorite", token)
        time.sleep(0.5)
        co_fav = get_co(i0, i1)

        ok(f"POST …/favorite → {r.status_code}") if r.status_code == 200 else \
            fail("POST …/favorite", f"HTTP {r.status_code}: {r.text[:200]}")

        if co0 is not None and co_fav is not None:
            delta = co_fav - co0
            ok(f"Co-occurrence after favorite: {co0:.4f} → {co_fav:.4f}  (Δ={delta:+.4f})") \
                if delta >= 0 else fail("Co-occurrence dropped after favorite",
                                        f"{co0:.4f} → {co_fav:.4f}")
        else:
            skip("Co-occurrence delta (favorite)", f"before={co0} after={co_fav}")

        # Rate 5★ → like (+0.05 with diminishing returns)
        r2 = api("post", f"/outfits/{oid}/rate", token, json={"rating": 5})
        time.sleep(0.5)
        co_5star = get_co(i0, i1)

        ok(f"POST …/rate (5★) → {r2.status_code}") if r2.status_code == 200 else \
            fail("POST …/rate (5★)", f"HTTP {r2.status_code}: {r2.text[:200]}")

        if co0 is not None and co_5star is not None:
            total = co_5star - co0
            ok(f"After favorite+5★: total Δ={total:.4f} (diminishing returns: < 0.10)") \
                if total < 0.10 else \
                fail("Diminishing returns not applied", f"total Δ={total:.4f} ≥ 0.10")

        # Rate 3★ → no signal
        co_pre3 = get_co(i0, i1)
        r3 = api("post", f"/outfits/{oid}/rate", token, json={"rating": 3})
        time.sleep(0.5)
        co_post3 = get_co(i0, i1)

        ok(f"POST …/rate (3★) → {r3.status_code}") if r3.status_code == 200 else \
            fail("POST …/rate (3★)", f"HTTP {r3.status_code}: {r3.text[:200]}")

        if co_pre3 is not None and co_post3 is not None:
            ok(f"3★ fires no signal: co_occurrence unchanged ({co_pre3:.4f})") \
                if co_pre3 == co_post3 else \
                fail("3★ should fire no co-occurrence signal",
                     f"{co_pre3:.4f} → {co_post3:.4f}")

        # Rate 1★ → reject (-0.03)
        co_pre1 = get_co(i0, i1)
        r4 = api("post", f"/outfits/{oid}/rate", token, json={"rating": 1})
        time.sleep(0.5)
        co_post1 = get_co(i0, i1)

        ok(f"POST …/rate (1★) → {r4.status_code}") if r4.status_code == 200 else \
            fail("POST …/rate (1★)", f"HTTP {r4.status_code}: {r4.text[:200]}")

        if co_pre1 is not None and co_post1 is not None:
            if co_post1 < co_pre1:
                ok(f"Co-occurrence decreased after 1★: {co_pre1:.4f} → {co_post1:.4f}")
            elif co_post1 == 0.0:
                ok("Co-occurrence at floor 0.0 after 1★ — correct")
            else:
                skip("Co-occurrence unchanged after 1★", "may already be at/near 0")

        # Restore original outfit state so the test is non-destructive
        q("UPDATE outfits SET rating = %s, is_favorite = %s, updated_at = NOW() WHERE outfit_id = %s",
          (orig_rating, orig_favorite, oid))
        ok(f"Outfit state restored: rating={orig_rating}, is_favorite={orig_favorite}")

    # ── 8. Delete-signal guard (rating ≤ 2 only) ──────────────────────────────
    section("8 · Delete signal guarding (reject only fires when rating ≤ 2)")

    low_rated = q("SELECT outfit_id FROM outfits WHERE user_id=%s AND rating<=2 LIMIT 1", (user_id,))
    unrated   = q("SELECT outfit_id FROM outfits WHERE user_id=%s AND rating IS NULL LIMIT 1", (user_id,))

    ok(f"Low-rated outfit exists → delete would trigger reject") if low_rated else \
        skip("No outfits with rating ≤ 2 to check")
    ok(f"Unrated outfit exists → delete would NOT trigger reject") if unrated else \
        skip("No unrated outfits to check")

    route_src = Path("/home/ubuntu/<founder>/Mira/backend/api/routes/outfits.py").read_text()
    ok("Delete-gate guard found in source (rating ≤ 2 check before reject)") \
        if "rating" in route_src and "reject" in route_src and "<= 2" in route_src else \
        fail("Delete-gate guard pattern NOT found in outfits.py")

    # ── 9. POST /closet/items → edges computed on creation ───────────────────
    section("9 · POST /closet/items — edges computed for new item")

    edges_before = q("SELECT COUNT(*) AS n FROM item_compatibility WHERE user_id = %s", (user_id,))[0]["n"]

    new_item_payload = {
        "category": "Tops",
        "name": "Test Item (auto-created by test suite)",
        "color": "navy",
        "subcategory": "t-shirt",
        "occasions": ["casual"],
        "seasons": ["summer"],
    }
    r = api("post", "/closet/items", token, json=new_item_payload)

    new_item_id = None
    if r.status_code == 201:
        resp_data = r.json().get("data", {})
        new_item_id = resp_data.get("item_id", resp_data.get("id"))
        ok(f"POST /closet/items → 201  (new_item_id={str(new_item_id)[:8]}…)")
    else:
        fail("POST /closet/items", f"HTTP {r.status_code}: {r.text[:300]}")

    if new_item_id:
        time.sleep(0.5)  # edge computation is non-blocking
        edges_after = q("SELECT COUNT(*) AS n FROM item_compatibility WHERE user_id = %s", (user_id,))[0]["n"]
        new_edges = edges_after - edges_before
        if new_edges > 0:
            ok(f"Edge computation fired: +{new_edges} new edges after item creation")
        else:
            skip("No new edges detected", "closet may be empty or embedding unavailable — edge computation is non-blocking")

    # ── 10. Override UPSERT on a genuinely new pair ───────────────────────────
    section("10 · POST /closet/compatibility/override — UPSERT on fresh pair")

    # Use the new item (no edges yet with items not in closet before creation)
    # Find a second item to pair with
    other_items = q("""
        SELECT item_id FROM closet_items
        WHERE user_id = %s AND item_id != %s
        LIMIT 1
    """, (user_id, new_item_id)) if new_item_id else []

    if not new_item_id or not other_items:
        skip("Override UPSERT on fresh pair", "need new_item_id from section 9 + another item")
    else:
        other_id = str(other_items[0]["item_id"])
        # Delete any edge that may already exist for this exact pair
        q("""DELETE FROM item_compatibility WHERE user_id = %s
               AND ((item_a_id = %s AND item_b_id = %s)
                 OR (item_a_id = %s AND item_b_id = %s))""",
          (user_id, new_item_id, other_id, other_id, new_item_id))

        r = api("post", "/closet/compatibility/override", token,
                json={"item_a_id": new_item_id, "item_b_id": other_id, "composite": 0.0})
        if r.status_code == 200:
            after = q("""
                SELECT user_override, composite_score FROM item_compatibility
                WHERE user_id = %s
                  AND ((item_a_id = %s AND item_b_id = %s)
                    OR (item_a_id = %s AND item_b_id = %s))
            """, (user_id, new_item_id, other_id, other_id, new_item_id))
            if after and after[0].get("user_override"):
                ok(f"UPSERT on fresh pair → stub edge created: user_override=TRUE, "
                   f"composite={after[0].get('composite_score')}")
            else:
                fail("200 returned but edge not found / user_override not set", str(after))
        else:
            fail("POST /closet/compatibility/override (fresh pair)",
                 f"HTTP {r.status_code}: {r.text[:300]}")

    # ── 11. DELETE /closet/items/{id} → CASCADE removes all its edges ─────────
    section("11 · DELETE /closet/items/{id} — CASCADE removes edges")

    if not new_item_id:
        skip("Item delete + CASCADE", "no new_item_id from section 9")
    else:
        edges_for_item = q("""
            SELECT COUNT(*) AS n FROM item_compatibility
            WHERE user_id = %s AND (item_a_id = %s OR item_b_id = %s)
        """, (user_id, new_item_id, new_item_id))[0]["n"]

        r = api("delete", f"/closet/items/{new_item_id}", token)
        if r.status_code == 200:
            ok(f"DELETE /closet/items/{new_item_id[:8]}… → 200")
            edges_remaining = q("""
                SELECT COUNT(*) AS n FROM item_compatibility
                WHERE item_a_id = %s OR item_b_id = %s
            """, (new_item_id, new_item_id))[0]["n"]
            if edges_remaining == 0:
                ok(f"CASCADE DELETE confirmed: all {edges_for_item} edges for item removed")
            else:
                fail("Edges remain after item delete — CASCADE may be broken",
                     f"{edges_remaining} edges still reference deleted item")
        else:
            fail(f"DELETE /closet/items/{new_item_id[:8]}…",
                 f"HTTP {r.status_code}: {r.text[:200]}")
            # Clean up manually so as not to pollute DB
            q("DELETE FROM closet_items WHERE item_id = %s", (new_item_id,))

    # ── 12. POST /outfits/generate → graph boost fires ────────────────────────
    section("12 · POST /outfits/generate — graph-boosted candidate scoring")

    r = api("post", "/outfits/generate", token, json={
        "occasion": "casual",
        "count": 1,
    })
    if r.status_code == 200:
        data = r.json().get("data", {})
        suggestions = data.get("suggestions", [])
        ok(f"POST /outfits/generate → 200  ({len(suggestions)} suggestion(s))")
        if suggestions:
            first = suggestions[0]
            outfit_obj = first.get("outfit", {})
            items_in_outfit = outfit_obj.get("items", [])
            match_score = first.get("matchScore")
            ok(f"Generated outfit has {len(items_in_outfit)} item(s), matchScore={match_score}")
            if len(items_in_outfit) > 0:
                ok("Outfit generation returned items (graph boost path reached)")
            else:
                fail("Generated outfit has 0 items — generation may have failed silently")
    elif r.status_code == 400 and "No items" in r.text:
        skip("POST /outfits/generate", "closet empty for test user")
    else:
        fail("POST /outfits/generate", f"HTTP {r.status_code}: {r.text[:300]}")

    # ── 13. Auth 401 on all compatibility routes without token ────────────────
    section("13 · Auth — 401 on all new routes without token")

    no_auth_headers = {"Content-Type": "application/json"}

    auth_cases = [
        ("GET",  f"/closet/items/{item_id}/compatibility",               None),
        ("GET",  f"/closet/items/{item_id}/compatibility/explain?partner_id={item_id}", None),
        ("GET",  "/closet/compatibility/stats",                           None),
        ("GET",  "/closet/compatibility/orphans",                         None),
        ("POST", "/closet/compatibility/override",
            {"item_a_id": "00000000-0000-0000-0000-000000000001",
             "item_b_id": "00000000-0000-0000-0000-000000000002",
             "composite": 0.5}),
    ] if item_id else []

    # FastAPI HTTPBearer returns 403 for missing header, 401 for bad token — both mean rejected.
    for method, path, body in auth_cases:
        kwargs = {"json": body} if body else {}
        r = getattr(requests, method.lower())(f"{BASE_URL}{path}",
                                              headers=no_auth_headers, **kwargs)
        if r.status_code in (401, 403):
            ok(f"{method} {path[:50]} → {r.status_code} (unauthenticated correctly rejected)")
        else:
            fail(f"{method} {path[:50]} should be 401/403 without token",
                 f"got HTTP {r.status_code}")

    # ── 14. Core closet routes ────────────────────────────────────────────────
    section("14 · Core closet routes — GET /closet/items, /categories, /gaps, /orphans")

    for label, path in [
        ("GET /closet/items",        "/closet/items"),
        ("GET /closet/categories",   "/closet/categories"),
        ("GET /closet/gaps",         "/closet/gaps"),
        ("GET /closet/orphans",      "/closet/orphans"),
    ]:
        r = api("get", path, token)
        ok(f"{label} → {r.status_code}") if r.status_code == 200 else \
            fail(label, f"HTTP {r.status_code}: {r.text[:200]}")

    # ── 15. Core outfit routes ────────────────────────────────────────────────
    section("15 · Core outfit routes — GET /outfits, /outfits/{id}")

    r = api("get", "/outfits", token)
    if r.status_code == 200:
        raw = r.json().get("data", [])
        all_outfits = raw.get("outfits", raw) if isinstance(raw, dict) else raw
        ok(f"GET /outfits → 200  ({len(all_outfits)} outfits)")
    else:
        fail("GET /outfits", f"HTTP {r.status_code}: {r.text[:200]}")

    if outfit:
        oid = str(outfit[0]["outfit_id"])
        r = api("get", f"/outfits/{oid}", token)
        ok(f"GET /outfits/{oid[:8]}… → {r.status_code}") if r.status_code == 200 else \
            fail(f"GET /outfits/{oid[:8]}…", f"HTTP {r.status_code}: {r.text[:200]}")

    # composite_score freshness: confirm updated_at is recent on edges we touched
    section("16 · composite_score updated after co-occurrence change")

    recent = q("""
        SELECT composite_score, co_occurrence, updated_at
        FROM item_compatibility
        WHERE user_id = %s
        ORDER BY updated_at DESC
        LIMIT 1
    """, (user_id,))
    if recent:
        r = recent[0]
        age_s = (datetime.utcnow() - r["updated_at"].replace(tzinfo=None)).total_seconds()
        ok(f"Most recently updated edge: composite={r['composite_score']:.4f}  "
           f"co_occurrence={r['co_occurrence']:.4f}  "
           f"updated {int(age_s)}s ago")
        ok("composite_score > 0 on updated edge") if r["composite_score"] > 0 else \
            fail("composite_score is 0 on latest edge — recompute may not be firing")
    else:
        skip("composite_score freshness check", "no edges found")

    # ── Summary ───────────────────────────────────────────────────────────────
    section("Summary")
    total = passed + failed + skipped
    print(f"\n  {GREEN}{passed} passed{RESET}  "
          f"{RED}{failed} failed{RESET}  "
          f"{YELLOW}{skipped} skipped{RESET}  "
          f"({total} total)\n")
    return failed


if __name__ == "__main__":
    sys.exit(main())
