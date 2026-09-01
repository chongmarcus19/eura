"""The commerce channel: products, links and images have to reach the artifacts.

WHAT THESE GATE. `send_message` has returned `products` / `shop_grade` / `shop_stash`
since the shop handler landed, and `coach_loop` copied an explicit key list that did not
include any of them — so every review packet the harness produced was transcript prose and
a commerce run graded the sentence, not the list. These tests are the reason that cannot
happen quietly again: one per hop, from the MCP result to the published file set.

`make gates-harness` runs them. CI does not — `harness/` is outside the backend-tests
working directory, which is the whole reason the Makefile exists.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict

import pytest

from harness.coach_loop import PAYLOAD_SKIP, CoachRun, CoachTurn, SandboxMCP


def _result(**over) -> dict:
    """A send_message return with a live shop turn in it."""
    base = {
        "response": "Three that would work.",
        "intent": "shop_for_item",
        "shop_enabled": True,
        "products": [
            {
                "title": "Tan Suede Trucker",
                "brand": "Taylor Stitch",
                "price": "$180",
                "source": "Nordstrom",
                "image_url": "https://cdn/x.jpg",
                "product_url": "https://www.nordstrom.com/s/x",
                "retailer_url": "https://www.nordstrom.com/s/x",
            }
        ],
        "shop_grade": {"count": 1, "all_have_image": True, "all_have_url": True},
        "shop_stash": "shop_test_20260826-120000.json",
        "some_new_channel": {"added": "later"},
    }
    base.update(over)
    return base


# --------------------------------------------------------------------------- #
# hop 1: the MCP result -> the turn record                                     #
# --------------------------------------------------------------------------- #


def _capture(result: dict) -> CoachTurn:
    """The exact copy block from run_coach_loop, applied to one result."""
    from harness import coach_loop

    turn = CoachTurn(n=1)
    prods = result.get("products")
    turn.products = prods if isinstance(prods, list) else []
    grade = result.get("shop_grade")
    turn.shop_grade = grade if isinstance(grade, dict) else {}
    turn.shop_stash = str(result.get("shop_stash") or "")
    turn.shop_enabled = result.get("shop_enabled")
    turn.intent = str(result.get("intent") or "")
    turn.payload = {k: v for k, v in result.items() if k not in coach_loop.PAYLOAD_SKIP}
    return turn


def test_products_reach_the_turn_record():
    t = _capture(_result())
    assert t.products[0]["brand"] == "Taylor Stitch"
    assert t.products[0]["retailer_url"].startswith("https://www.nordstrom.com")
    assert t.shop_stash.endswith(".json")
    assert t.shop_enabled is True


def test_the_copy_block_in_the_loop_actually_reads_these_keys():
    """Guards the hop the dataclass cannot: a field can exist and never be filled.

    This is the failure that happened — `reference_cards` was added to CoachTurn AND to the
    copy block, `products` was added to neither, and the dataclass alone would have passed.
    """
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "coach_loop.py"
    body = src.read_text(encoding="utf-8")
    for key in ("products", "shop_grade", "shop_stash", "shop_enabled", "payload"):
        assert f'turn.{key} =' in body, f"coach_loop never assigns turn.{key}"
        assert f'result.get("{key}")' in body or key == "payload", key


def test_payload_keeps_an_unknown_channel_and_drops_the_promoted_ones():
    """`payload` is the backstop for the NEXT key someone adds to send_message and forgets
    here — which is precisely how products went missing. It must not re-carry what is
    already promoted, or every artifact doubles."""
    t = _capture(_result())
    assert t.payload["some_new_channel"] == {"added": "later"}
    for promoted in ("products", "shop_grade", "response", "intent"):
        assert promoted not in t.payload


def test_payload_never_carries_the_assembled_prompt():
    """Prompt excerpts run to tens of thousands of characters per turn and would bury the
    signal in every run.json — the reason the copy block was an allowlist to begin with."""
    t = _capture(_result(prompt="x" * 50_000, user_message="y" * 9_000))
    assert "prompt" not in t.payload and "user_message" not in t.payload
    assert {"prompt", "user_message"} <= PAYLOAD_SKIP


def test_a_turn_with_no_commerce_keeps_empty_containers_not_none():
    t = _capture({"response": "hi", "intent": "general_chat"})
    d = asdict(t)
    assert d["products"] == [] and d["shop_grade"] == {} and d["shop_stash"] == ""
    assert d["shop_enabled"] is None  # 'nothing reported', distinct from False


# --------------------------------------------------------------------------- #
# hop 2: the turn record -> the human transcript                               #
# --------------------------------------------------------------------------- #


def test_the_transcript_prints_the_products_and_names_the_store():
    run = CoachRun(persona_id="p", user_id="test_x")
    run.turns.append(_capture(_result()))
    run.turns[0].said = "find me a jacket"
    run.turns[0].eura = "Three that would work."
    text = run.transcript()
    assert "Tan Suede Trucker" in text
    assert "https://www.nordstrom.com/s/x" in text
    assert "[store: nordstrom.com]" in text


def test_an_interstitial_is_called_out_and_a_direct_store_link_is_not():
    """THE BADGE THAT WAS WRONG IN THE DAMAGING DIRECTION. It keyed on `retailer_url`, which
    services/mart/retailer_links.py stamps ONLY on the Google-Shopping lane. Run
    coach-shop_live-warm-321e4aef (2026-08-26) came back with fifteen products under
    EURA_SHOP_OPENWEB_PRIMARY, every one a direct `taylorstitch.com/products/...` page with
    no token to resolve — and all fifteen were badged "google (unresolved)". A reviewer told
    the links are broken stops reading the cards, and "100% of commerce links dead" is the
    opposite of what happened."""
    r = _result()
    r["products"][0].pop("retailer_url")
    r["products"][0]["product_url"] = "https://www.google.com/shopping/product/1"
    run = CoachRun(persona_id="p", user_id="test_x")
    run.turns.append(_capture(r))
    assert "GOOGLE INTERSTITIAL" in run.transcript()

    # The open-web shape: a direct store page, no retailer_url, and NOT a failure.
    r2 = _result()
    r2["products"][0].pop("retailer_url")
    r2["products"][0]["product_url"] = "https://www.taylorstitch.com/products/emlen-pant"
    run2 = CoachRun(persona_id="p", user_id="test_x")
    run2.turns.append(_capture(r2))
    text = run2.transcript()
    assert "store: taylorstitch.com" in text
    assert "INTERSTITIAL" not in text


@pytest.mark.parametrize(
    "prod,expected",
    [
        ({"product_url": "https://www.taylorstitch.com/products/x"}, "direct"),
        ({"product_url": "https://x.com/p", "retailer_url": "https://x.com/p"}, "resolved"),
        ({"product_url": "https://www.google.com/shopping/product/1"}, "interstitial"),
        ({"product_url": "https://googleadservices.com/aclk?x=1"}, "interstitial"),
        ({}, "none"),
    ],
)
def test_the_two_copies_of_link_status_agree(prod, expected):
    """This predicate exists twice — here in the harness and canonically in
    services/mart/harness/shop_report.py — because the harness never imports the backend and
    the transcript is the artifact most people open. backend/tests/test_shop_report.py runs
    the SAME table against the other copy. If they ever disagree about what a store link is,
    one of these two tests fails."""
    from harness.coach_loop import _link_status

    assert _link_status(prod)[0] == expected


def test_a_shop_turn_with_the_gate_off_says_so_in_the_transcript():
    """The failure this exists to stop: reading a config fact as a product finding. With the
    gate off there are no products BY CONSTRUCTION, and a deflection is the flag rather than
    her judgement."""
    run = CoachRun(persona_id="p", user_id="test_x")
    t = _capture({"intent": "shop_for_item", "shop_enabled": False, "response": "not yet"})
    t.eura = "I'm not pulling up products just yet."
    run.turns.append(t)
    assert "gate OFF" in run.transcript()


def test_a_normal_turn_adds_no_commerce_noise():
    run = CoachRun(persona_id="p", user_id="test_x")
    t = _capture({"response": "Navy blazer, white tee.", "intent": "coaching"})
    t.said, t.eura = "what do I wear", "Navy blazer, white tee."
    run.turns.append(t)
    text = run.transcript()
    assert "[PRODUCT" not in text and "[SHOP]" not in text


# --------------------------------------------------------------------------- #
# hop 3: the run -> what gets published                                        #
# --------------------------------------------------------------------------- #


def test_the_commerce_report_is_in_the_published_coach_file_set():
    """The images are baked on a box that powers itself off 15 minutes later. A report that
    is written and not uploaded is a report nobody can ever read."""
    from harness.publish import RUN_FILES

    assert "shop_report.html" in RUN_FILES["coach"]
    assert "run.json" in RUN_FILES["coach"]


# --------------------------------------------------------------------------- #
# the gate itself: the switch has to reach the server                          #
# --------------------------------------------------------------------------- #


def test_run_coach_loop_forwards_the_shop_gate_to_send_message():
    """Until this argument existed there was no path from a run trigger to EURA_SHOP_ENABLED,
    so a scripted commerce pack could only ever measure the deflection arm."""
    from harness.coach_loop import run_coach_loop
    from harness.scenario import Persona

    seen: list[dict] = []

    class _Stub:
        USER_PREFIX = "test_"

        async def reset(self, user_id):
            return {}

        async def set_profile(self, user_id, persona):
            return {}

        async def send_message(self, user_id, text, **kw):
            seen.append(kw)
            return {"response": "ok"}

        async def end_session(self, user_id):
            return {}

    class _Driver:
        closet_known = True

        async def next_turn(self, prev, seed=""):
            return "hello"

    run = asyncio.run(
        run_coach_loop(
            Persona(id="p"), _Driver(), _Stub(), "test_p", turns=2, shop="on"
        )
    )
    assert len(seen) == 2
    assert all(kw["shop"] == "on" for kw in seen)
    # Sticky server-side, but sent every turn so a mid-run server restart cannot lose it.
    assert all(kw["shop_async"] == "immediate" for kw in seen)
    assert run.turns[0].eura == "ok"


def test_the_sandbox_server_does_not_get_an_argument_it_has_never_had():
    """`sandbox_coach` takes `shop` and NOT `shop_async`. An unknown kwarg is a schema error
    that kills turn 1 — a harness defect wearing a server error's clothes."""
    calls: list[dict] = []

    class _Sandbox(SandboxMCP):
        async def _call(self, tool, args):
            calls.append({"tool": tool, **args})
            return {"response": "ok"}

    mcp = _Sandbox.__new__(_Sandbox)
    mcp.dropped_profile_keys = []
    mcp.dropped_turn_keys = []
    asyncio.run(mcp.send_message("test_sim_x", "hi", shop="on", shop_async="immediate"))
    assert calls[0]["shop"] == "on"
    assert "shop_async" not in calls[0]
    # Reported, not swallowed — the same rule set_profile follows for dropped profile keys.
    assert mcp.dropped_turn_keys == ["shop_async"]


@pytest.mark.parametrize("bad", ["maybe", "true", ""])
def test_the_remote_trigger_rejects_a_bad_gate_before_booting_the_box(bad):
    """The run is DETACHED: an unvalidated value boots an instance, reports 'started', and
    dies on the box with the caller none the wiser."""
    from harness.remote_mcp.server import run_coach

    out = run_coach(shop=bad)
    assert "error" in out and "shop" in out["error"]


# --------------------------------------------------------------------------- #
# what the first live run caught                                              #
# --------------------------------------------------------------------------- #


def test_the_report_is_rendered_before_the_mcp_session_is_closed():
    """Run coach-should_i_buy-warm-bed762a5, 2026-08-26: the run completed, the scorecard
    was clean, and the commerce artifact was silently absent — `_write_shop_report` sat
    after the `finally` that calls `mcp.close()`, so it asked a closed session and logged
    "MCPClient.spawn() must be awaited before calling tools" into the run notes.

    The worst shape of failure: nothing fails, the thing just is not there. Asserted on
    source order because the alternative is standing up a whole `drive()` run, and the
    defect is precisely an ordering one.
    """
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "coach_drive.py").read_text(encoding="utf-8")
    render = src.index("await _write_shop_report(")
    close = src.index("await close()")
    assert render < close, "the shop report is rendered against an already-closed MCP session"


def test_a_dead_session_leaves_a_note_rather_than_killing_the_run():
    """Belt to the braces above. The transcript and scorecard are the run's primary
    artifacts; losing a finished run to a rendering error would be the worse trade."""
    import asyncio
    from pathlib import Path
    import tempfile

    from harness.coach_drive import _write_shop_report

    class _Dead:
        async def _call(self, tool, args):
            raise RuntimeError("MCPClient.spawn() must be awaited before calling tools")

    run = CoachRun(persona_id="p", user_id="test_x")
    run.turns.append(CoachTurn(n=1, said="hi", eura="hello"))
    with tempfile.TemporaryDirectory() as d:
        out = asyncio.run(_write_shop_report(Path(d), run, _Dead()))
    assert out is None
    assert any("shop_report" in n for n in run.notes)


def test_the_commerce_pack_uses_explicit_search_language():
    """`should_i_buy` cannot reach shop_for_item and is not meant to — intent_classifier.py
    routes desire-without-a-search-verb to suggest_improvements on purpose. The live run
    proved the consequence: gate on, shop_enabled True on all five turns, zero turns
    routed to the shop handler. A commerce pack has to say the verb."""
    from harness.coach_drive import PACKS

    verbs = ("look for", "find ", "pull up", "show me options", "where can i get", "search for")
    opener = PACKS["shop_live"]["replies"][0].lower()
    assert any(v in opener for v in verbs), "shop_live's opener has no explicit search verb"


class TestTheResolvedShopQueryIsOnTheRecord:
    """F6 (Phase G, W0.7) — the provenance of a search was inferred, and one condition turned on it.

    The handler computes the query and returns it as `data["query"]`; nothing forwarded it, so
    `run.json` carried the products and the grade and not the thing that produced them. The Phase F
    report could only say A3's veto "fired and passed" by re-deriving the predicate by hand, on the
    one condition whose whole subject is which query ran.

    The utterance is not the query. Between them sit segmentation, prior-query adjustment, cleaning,
    modifier re-injection and a word cap, and `last_shop_query` persistence means turn 3's search
    can be shaped by turn 1's noun.
    """

    def test_the_turn_carries_the_field(self):
        from harness.coach_loop import CoachTurn

        t = CoachTurn(n=1, said="", eura="")
        assert hasattr(t, "shop_query")
        assert hasattr(t, "shop_budget_max")

    def test_it_is_serialised_into_run_json(self):
        from harness.coach_loop import CoachTurn

        t = CoachTurn(n=1, said="", eura="")
        t.shop_query = "graphic hoodie"
        t.shop_budget_max = 200
        d = t.__dict__
        assert d.get("shop_query") == "graphic hoodie"
        assert d.get("shop_budget_max") == 200

    def test_it_is_not_swallowed_by_the_payload_backstop(self):
        """A promoted field that stays in `payload` is a field two readers disagree about."""
        from harness.coach_loop import PAYLOAD_SKIP

        assert "shop_query" in PAYLOAD_SKIP
        assert "shop_budget_max" in PAYLOAD_SKIP

    def test_the_mcp_forwards_it(self):
        """R4 — the writer. The handler has always had it; the seam is what dropped it."""
        import inspect
        import sys
        from pathlib import Path

        backend = str(Path(__file__).resolve().parents[2] / "backend")
        if backend not in sys.path:
            sys.path.insert(0, backend)
        from eura_mcp import server as _srv

        src = inspect.getsource(_srv)
        assert '"shop_query"' in src, "the MCP no longer forwards the resolved query"

    def test_the_transcript_prints_it(self):
        """A field only a script can read is a field a human reviewer never sees, and this round's
        governing finding is that the transcripts carry what the scorecards miss."""
        import inspect

        from harness import coach_loop

        assert "[SHOP-QUERY]" in inspect.getsource(coach_loop.CoachRun.transcript)
