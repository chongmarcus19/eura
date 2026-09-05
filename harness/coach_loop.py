"""Qwen talks to Eura, for the build loop and for the sandbox.

Both surfaces take the user's turn as a single string — `send_message(text=...)`
on `eura_mcp`, `sandbox_coach(text=...)` on `sandbox_mcp` — and `sandbox_coach`
is itself a thin wrapper over `send_message`. So one loop covers both, and the
only thing that differs is which server it is pointed at.

The reason to move this off CC is not per-turn cost. It is that the build loop's
whole value is volume and consistency: fifty personas walked through a coaching
arc, each one the same person on Tuesday as on Friday. A tester who drifts in and
out of character contaminates precisely the signal being graded.

COLD vs WARM is the axis this loop exists to run both sides of. WARM seeds `owns`,
so Eura starts already knowing the wardrobe. COLD seeds nothing — the closet stays
private to the persona and she has to coach it out of him, which is the real
product condition because there is no closet upload. The seeding side and the
persona brief MUST agree, so `run_coach_loop` derives both from one flag.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .mcp_client import MCPClient, MCPToolError
from .persona_driver import PersonaDriver
from .scenario import Persona

__all__ = [
    "CoachRun",
    "CoachTurn",
    "EuraMCP",
    "SandboxMCP",
    "eura_text",
    "run_coach_loop",
    "seed_args",
]


class EuraMCP(MCPClient):
    """`eura-profile-injection` — the default, already the base class's target."""

    SERVER_MODULE = "eura_mcp.server"
    USER_PREFIX = "test_"
    #: `send_message` takes verdict_photo/photo_folder — this is the server pinned images need.
    SUPPORTS_VERDICT_PHOTO = True


class SandboxMCP(MCPClient):
    """`eura-sandbox` — the persistent loop. sandbox_coach wraps send_message.

    Three things differ from the profile-injection server, and each one fails
    QUIETLY rather than loudly if it is ignored:

      1. `sandbox_coach` is ASYNC BY DEFAULT. With `wait="auto"` it returns
         `{status:'building', job_id}` and the reply lands later via
         `sandbox_coach_status`. A caller that treats that handle as the turn
         finds no spoken line in it, records an empty reply, and then feeds ""
         to the persona as if Eura had said nothing — a transcript that reads as
         a mute stylist and is actually an unread job ticket. So we poll.
         `wait="sync"` is NOT the fix: the server's own docstring says the first
         turn's cold start can exceed the MCP's 4-minute ceiling, which is
         precisely why the async path exists.
      2. `sandbox_create` takes a NARROWER profile than `set_profile` — no
         `colors`, no `sessions_summary`. Passing the full persona dict is a
         schema error, so we filter, and we report what was dropped rather than
         silently seeding a thinner user than the caller asked for.
      3. `user_id` must start with `test_sim_`, not `test_`.
    """

    SERVER_MODULE = "sandbox_mcp.server"
    USER_PREFIX = "test_sim_"
    #: `sandbox_coach` has no verdict_photo. Declared rather than inferred, so a pinned image
    #: is refused up front instead of being filtered into `dropped_turn_keys` and reported at
    #: the bottom of an artifact nobody opens until the photo turns come back text-only.
    SUPPORTS_VERDICT_PHOTO = False

    #: sandbox_create's signature, minus user_id. Anything else is a schema error.
    _CREATE_KEYS = (
        "persona_id",
        "blank",
        "taste_identity",
        "known_facts",
        "owns",
        "occasion",
    )

    #: Seconds between polls, and the ceiling before a turn is called lost. The
    #: first turn pays controller + knowledge + embedding warm-up, and the server
    #: warns that can exceed four minutes, so the ceiling is generous on purpose.
    POLL_SECONDS = 3.0
    POLL_TIMEOUT = 900.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.dropped_profile_keys: list[str] = []
        self.dropped_turn_keys: list[str] = []

    #: `sandbox_coach` takes `shop` and `camera_result`, and NOT `shop_async` — the sandbox
    #: owns its own job lifecycle, so the immediate/deferred choice is not its to make. Same
    #: class of mismatch as `_CREATE_KEYS` above and handled the same way: filter and report,
    #: because an unknown kwarg is a SCHEMA ERROR that kills the turn, and a run that dies on
    #: turn 1 because the caller forwarded a flag this server never had is a harness defect
    #: wearing a server error's clothes.
    _COACH_KEYS = ("shop", "camera_result", "wait")

    async def send_message(self, user_id: str, text: str, **kwargs: Any) -> dict:
        args = {k: v for k, v in kwargs.items() if k in self._COACH_KEYS}
        self.dropped_turn_keys = sorted(k for k in kwargs if k not in self._COACH_KEYS)
        first = await self._call(
            "sandbox_coach", {"user_id": user_id, "text": text, **args}
        )
        job_id = first.get("job_id")
        if first.get("status") != "building" or not job_id:
            return first  # a synchronous turn, or a shape we should not guess at
        return await self._await_job(user_id, str(job_id))

    async def _await_job(self, user_id: str, job_id: str) -> dict:
        waited = 0.0
        while waited < self.POLL_TIMEOUT:
            await asyncio.sleep(self.POLL_SECONDS)
            waited += self.POLL_SECONDS
            job = await self._call(
                "sandbox_coach_status", {"user_id": user_id, "job_id": job_id}
            )
            status = job.get("status")
            if status == "complete":
                return job
            if status == "failed":
                raise MCPToolError(
                    "sandbox_coach", str(job.get("error") or "job failed"), job
                )
            # A stale id means the server restarted mid-run. Polling on would burn
            # the whole timeout waiting for a job that no longer exists.
            if status == "unknown":
                raise MCPToolError(
                    "sandbox_coach", f"job {job_id} is unknown (server restarted?)", job
                )
        raise MCPToolError(
            "sandbox_coach",
            f"job {job_id} did not finish within {self.POLL_TIMEOUT:.0f}s",
        )

    async def set_profile(self, user_id: str, persona: dict[str, Any]) -> dict:
        args = {k: v for k, v in persona.items() if k in self._CREATE_KEYS}
        self.dropped_profile_keys = sorted(
            k for k in persona if k not in self._CREATE_KEYS
        )
        return await self._call("sandbox_create", {"user_id": user_id, **args})

    async def reset(self, user_id: str) -> dict:
        return await self._call("sandbox_reset", {"user_id": user_id})

    async def end_session(self, user_id: str) -> dict:
        """No-op: this server has no `end_session`, and does not need one.

        The profile-injection server pools ONE controller per user, so a run must
        evict the session or only the first of a batch ever distils. The sandbox
        owns that lifecycle itself — `sandbox_coach` writes the transcript and
        session memory, and distillation happens on its own terms. Calling the
        eura tool here would raise on every sandbox run and leave a note that
        reads like a failure, so the difference is stated rather than swallowed.
        """
        return {"skipped": "sandbox manages its own session lifecycle"}


# What send_message reports about the reasoned turn, kept per turn (board #3 / Phase 2).
# verdict_active is the per-turn section gate — the C1/C2 fix — and the user_msg_* flags say whether
# the held read and its rules reached the USER message, which is where they land and where nothing
# else can see them.
REASONED_TURN_FIELDS: tuple[str, ...] = (
    "verdict_active",
    "verdict_disposition",
    "verdict_frame_hash",
    "user_msg_captured",
    "user_msg_has_followup_rule",
    "user_msg_has_choose_rule",
    "user_msg_has_lead_rule",
    # Pass 22, injection-side (board #29 item 2). The whole behavioural delta of f6288dc3, and the
    # one field that separates "she was told to hold the opinion and did not" from "the gate never
    # fired" — a distinction a transcript cannot make.
    "prompt_has_opinion_hold",
)


#: THE SECOND COPY, DELIBERATELY. The canonical one is
#: `services/mart/harness/shop_report.link_status`, which the HTML report uses. The harness
#: speaks to the backend over stdio and never imports it, so this predicate cannot be shared
#: across that boundary — and the transcript is the artifact most people actually open, so it
#: cannot go without. Kept to eight lines and gated on the same cases in both suites
#: (harness/tests/test_commerce_capture.py and backend/tests/test_shop_report.py); if the two
#: ever disagree about what a store link is, those tests are where it shows.
_GOOGLE_HOSTS = ("google.com", "google.co.uk", "googleadservices.com")

#: Mirrors services/mart/harness/shop_report.LANE_LABELS — the harness cannot import it (stdio
#: boundary), and both suites pin the same mapping.
_LANE_LABELS = {"catalog": "Shopify Catalog", "serpapi": "SerpAPI (open web)"}


def _link_status(prod: dict[str, Any]) -> tuple[str, str]:
    """Does this product's buy link go to a shop? -> (resolved|direct|interstitial|none, host).

    NOT keyed on `retailer_url` alone, which is what it was and which was wrong in the
    damaging direction: that field is stamped only on the Google-Shopping lane, so with
    EURA_SHOP_OPENWEB_PRIMARY on, fifteen direct `taylorstitch.com/products/...` links all
    read as "unresolved" in the first live commerce run. A reviewer told the links are broken
    stops reading the cards.
    """
    from urllib.parse import urlparse

    url = str(prod.get("product_url") or prod.get("url") or "").strip()
    if not url:
        return "none", ""
    host = urlparse(url).netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    if any(host == g or host.endswith("." + g) for g in _GOOGLE_HOSTS):
        return "interstitial", host
    return ("resolved" if prod.get("retailer_url") else "direct"), host


@dataclass
class CoachTurn:
    n: int
    said: str = ""
    eura: str = ""
    error: str = ""
    # The MCP already grades the build loop per turn (`build_loop`: proposed_items,
    # named_specific, asked_gap, camera_invite, capability_leak). Keeping it means
    # a run is scorable without a second model reading the transcript back — and
    # scoring off the server's own signal beats re-deriving it from prose here.
    build_loop: dict[str, Any] = field(default_factory=dict)
    intent: str = ""
    knowledge_fired: list[Any] = field(default_factory=list)
    latency_ms: Any = None
    # SAME ARGUMENT AS build_loop ABOVE, for the reasoned turn (board #3 / Phase 2). send_message
    # already reports which coaching arm ran and what reached the USER message; keeping it means a
    # four-turn run is scorable mechanically instead of by reading transcripts back.
    #
    # These are the fields Phase 2's per-turn assertions are defined on, and they cannot be
    # re-derived from prose: `verdict_active` is a prompt-assembly fact, and the user_msg_* flags
    # describe FOLLOW_UP_RULE / CHOOSE_RULE / LEAD_RULE, which are injected into the user message and
    # never appear in what Eura says. Dropping the result dict on the floor is what made the harness
    # unable to see them at all.
    reasoned: dict[str, Any] = field(default_factory=dict)
    # I1/I2 — what the post-generation rewriter chain did to this turn. Same argument as
    # build_loop and reasoned above, and the sharpest case for it: a malformed line in a
    # transcript is UNATTRIBUTABLE without this. The 2026-08-20 batch shipped six of them
    # and the only trace was a span COUNT in the process log, so the diagnosis had to be
    # done by reading regex tables and reconstructing inputs by hand. `validity_fires` and
    # `malformed_out` are the two the A1/A2 hard gates read straight off the artifact.
    rewrite: dict[str, Any] = field(default_factory=dict)
    # A16 — what the user would have SEEN alongside this line. Empty list means the
    # turn produced no card; the flag being off is one reason for that and the trigger
    # not matching is another, which is why the field is recorded rather than inferred.
    reference_cards: list[Any] = field(default_factory=list)
    # WHY the strip above is as full or as empty as it is. `reference_cards: []` was the only
    # signal, and it is the same value for three different facts — the feature is off, a gate
    # declined, the index had no honest illustration. This round adds five suppression rules on
    # top of that, so an unattributable silence would have made every one of them unreadable.
    # Empty list = the gate ran and said nothing; the key is only empty when the turn never
    # reached the gate. Grep-stable tokens, same vocabulary as the Railway log line.
    reference_card_outcomes: list[Any] = field(default_factory=list)
    # A6/A7 — what the session believed about his wardrobe and his calendar at the END
    # of this turn. Recorded per turn rather than once at the end because the interesting
    # question is almost always WHEN a fact arrived: "she recommended buying his polo at
    # T5" and "she never recorded the polo at all" read identically in prose, and they
    # are a behaviour bug and a state bug respectively.
    conversation_state: dict[str, Any] = field(default_factory=dict)
    # X4 — WHAT THIS TURN SAVED. `send_message` has returned `state_diff` since the MCP was
    # built (server.py:832) and this loop's hand-written key list never copied it, so
    # `coach_scorecard.py:1822` -- `card.facts_saved.setdefault(...)` off
    # `_t.state_diff["known_facts_changed"]` -- read None on every turn of every run ever
    # scored. The field HAD a writer, which is why the writer guard passed it; it never had an
    # input. The carryover line has read "0 fact(s) saved this run" since it was written, and
    # the guard's own exemption blamed a missing writer and sent the next reader to the wrong
    # file. Found 2026-08-29 by the turn-attribute check in tests/test_field_writers.py, which
    # exists now so the next one is not found by accident either.
    state_diff: dict[str, Any] = field(default_factory=dict)
    # A10 — THE EXACT ERROR STRING FROM A FAILED REASONER CALL, verbatim and never counted at
    # the source. `send_message` has returned `reasoner_error` since the injected-failure work
    # (server.py:740) with the absent-key contract -- no key means the reasoner did not fail --
    # and this loop's hand-written key list did not copy it, so condition 3's schema-failure
    # rate has never had an input. `phase_c_data` reports signatures whole for the reason that
    # applies here too: the audit and the crossed replay were only ever shown to share a
    # failure by carrying the string, and a rate would have hidden that.
    reasoner_error: str = ""
    # R2/1c — WHICH KIND OF READ THIS TURN GOT: refused / broke / complied.
    #
    # ADDED AFTER THE CANARY DROPPED IT, and the drop is the same defect one file over. The MCP
    # has emitted `read_outcome` since the 1b commit; this loop's hand-written key list did not
    # copy it, so it arrived at `run.json` as absent -- exactly what the comment above
    # `reasoner_error` describes happening to THAT field, in the same list, for the same reason.
    # Family 25 with my own name on it, one commit after adding a test that asserts other
    # people's fields survive to `to_dict`.
    #
    # 1b's exit is unreadable without it: a fire where the stage refuses every time reads
    # "15/15 terminal" while never exercising the arm that fabricates.
    read_outcome: str = ""
    # W0.3 — WHY THIS TURN SHIPPED A CANNED APOLOGY, when it did.
    #
    # The 2026-09-04 round found 8 hiccups in 142 runs, 5 of them on turn 1, and could not name
    # the cause of ONE. `_note_canned_turn` had been writing `controller_error` to the DB turn
    # record since R1 — the instrument existed and stopped one layer short of every reader, which
    # is the same shape as the two comments directly above this one.
    #
    # Carries the whole dict (site, exception type, intent, and whether the turn REACHED THE
    # MODEL) rather than a rate. `controller_error_reached_model` is the split the turn-1 probe
    # exists to make: absent model leg means it failed before the call, present means after, and
    # cold-pool / prompt-cache-miss are only testable once those two populations separate.
    controller_error: dict[str, Any] = field(default_factory=dict)
    #: COST CAPTURE — input_tok / output_tok / cache_read / cache_write for this turn's coaching
    #: call. The backend has recorded these since the cache-thrash work and nothing carried them
    #: out, so no wave has ever been able to say what it cost. Empty on a turn that made no call.
    usage: dict[str, Any] = field(default_factory=dict)
    # WORKSTREAM B — which format instruction THIS turn carried, stamped from the pack rather
    # than inferred from her reply. Inferring the instruction out of the user's phrasing is a
    # second detector that can be wrong, and a grid whose rows are wrong grades the wrong thing
    # silently. Empty on every turn that is not a format cell.
    format_check: dict[str, Any] = field(default_factory=dict)
    # THE COMMERCE CHANNEL (2026-08-26). `send_message` has returned these since the shop
    # handler landed — `products` carries title/brand/price/source/image_url/product_url/
    # retailer_url, `shop_stash` names the file where the images were baked at capture — and
    # this loop copied an explicit key list that did not include any of them. So every review
    # packet the harness has ever produced was transcript prose: a commerce run graded the
    # SENTENCE and was blind to what was actually returned, which is the half that matters
    # commercially. "She named three jackets" and "she named three jackets and two links were
    # dead" are the same artifact without this.
    #
    # `shop_enabled` is recorded on EVERY turn, including the ones that returned nothing, and
    # that is the point: with the gate off there are no products by construction, and without
    # the flag on the record "the search was never run" is indistinguishable from "the search
    # came back empty" — a config fact read as a product finding.
    products: list[Any] = field(default_factory=list)
    shop_grade: dict[str, Any] = field(default_factory=dict)
    shop_stash: str = ""
    shop_enabled: Any = None
    # F6 (Phase G, W0.7) — THE QUERY THAT WAS ACTUALLY SEARCHED, not the utterance that prompted
    # it. The two differ by every stage between them: segmentation, prior-query adjustment,
    # cleaning, modifier re-injection and the word cap. Without this the provenance of a search has
    # to be inferred backwards from the products, which is what left condition 3 unable to say
    # whether the referent veto had fired, passed, or never run. Empty on a turn that resolved no
    # query, which is NOT the same as a turn that searched and found nothing — `shop_grade` says
    # which.
    shop_query: str = ""
    shop_budget_max: Any = None
    # THE PHOTO THIS TURN CARRIED, and what she made of it (board CAMERA-AND-IMAGE-TESTING,
    # A2/A3). `verdict_photo` is the filename that was pinned to this turn — recorded even
    # though the pack also states it, because a run artifact that cannot say which picture
    # turn 3 held is a run whose finding cannot be reproduced. `verdict` is the full artifact
    # `send_message` returns on a turn that computed one: the key is ABSENT on turns that did
    # not, so an empty dict here means "no verdict this turn" and never "an empty verdict".
    verdict_photo: str = ""
    verdict: dict[str, Any] = field(default_factory=dict)
    # HOW LONG SHE TOOK TO LOOK. `latency_ms` above times the COACHING turn only — the reasoner
    # runs before that timer starts — so on a photo turn the two are different halves and neither
    # is the total. Kept separate rather than summed: "11s to look, 6s to talk" is the fact that
    # says which half to optimise, and one number loses it. None on a turn with no photo, which is
    # not the same as 0.
    reasoner_ms: Any = None
    a_ms: Any = None
    b_ms: Any = None
    # A2 — WHETHER THE LOOK WAS HIDDEN OR WAITED FOR. `reasoner_ms` says how long she took
    # to look; it cannot say whether the user was speaking through it. The reasoner fires at
    # frame arrival on an independent channel, so on the live path some or all of it can land
    # behind the user's own turn — and nobody has ever measured which. Absent on a turn with
    # no photo. NOTE this stays empty in harness runs BY CONSTRUCTION: `verdict_photo` pins
    # the photo and the utterance to the same turn, so the harness is serial and can only
    # ever answer "fully blocking". The field rides here so a live/local capture can be read
    # with the same tooling, not because a pack will fill it.
    prewarm_ordering: dict[str, Any] = field(default_factory=dict)
    # (a) — THE FULL PAYLOAD, once. Every key send_message returned that is not already
    # promoted to a named field above. Named fields stay the interface the scorecards and
    # gates read; this is the backstop for the next channel someone adds to the MCP and
    # forgets to add here, which is exactly how the commerce keys above went missing for
    # months. Prompt excerpts and the assembled user message are excluded by name — they
    # would bloat every artifact and bury the signal.
    payload: dict[str, Any] = field(default_factory=dict)


#: Keys `payload` does NOT keep: already promoted to a named field, or big enough to bury
#: the artifact. `prompt`/`user_message` run to tens of thousands of characters per turn.
PAYLOAD_SKIP: frozenset[str] = frozenset(
    {
        "response",
        "build_loop",
        "intent",
        "knowledge_fired",
        "latency_ms",
        "rewrite",
        "reference_cards",
        "reference_card_outcomes",
        "conversation_state",
        "products",
        "shop_grade",
        "shop_stash",
        "shop_enabled",
        "shop_query",
        "shop_budget_max",
        "verdict",
        "reasoner_ms",
        "a_ms",
        "b_ms",
        "prewarm_ordering",
        "prompt",
        "user_message",
        "system_prompt",
        "coaching_prompt",
        *REASONED_TURN_FIELDS,
    }
)


def _render_in_budget(grade) -> str:
    """How `all_in_budget` reads in the transcript. Mirrors `eura_mcp.build_loop.render_in_budget`
    rather than importing it — the harness deliberately takes no backend imports, the same reason
    the floor tokens are mirrored here — and is drift-checked by a test.

    "in_budget None" is not a value a reader can act on: it means either "he named no ceiling" or
    "he named one and the parse dropped it", which are a non-finding and a P0. For the whole
    20-run batch those were the same three characters.
    """
    g = grade or {}
    v = g.get("all_in_budget")
    if v is None:
        return "no ceiling parsed"
    ceiling = g.get("budget_max")
    suffix = f" (${ceiling:g})" if isinstance(ceiling, (int, float)) else ""
    return ("all within" if v else "SOME OVER") + suffix


@dataclass
class CoachRun:
    persona_id: str
    user_id: str
    cold: bool = False
    scenario: dict[str, Any] = field(default_factory=dict)
    turns: list[CoachTurn] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def transcript(self) -> str:
        """The human-readable artifact. Anything a reviewer has to judge belongs HERE
        and not only in run.json — a finding that lives one file away from where the
        reviewer is looking is a finding nobody acts on."""
        out = []
        # A6/A7 — the last state line printed, so an unchanged one is not repeated on
        # every turn. Six identical [STATE] lines is the same noise as a log line: the
        # reviewer stops reading it, and the ONE turn where it moved is the turn that
        # mattered.
        last_state_line = ""
        for t in self.turns:
            # BEFORE the user's line, because that is the order it happened: he holds the
            # phone up and then says something about what is in frame. A transcript that
            # shows the words without the photo is a transcript of half the turn.
            if t.verdict_photo:
                # THE LOOK LATENCY RIDES WITH THE PHOTO, in the artifact a reviewer opens. It is
                # in run.json either way, and a number that lives one file away from where the
                # reviewer is looking is a number nobody reads — which is how the reasoner's own
                # timings sat unused in a jsonl while every report quoted the coaching latency.
                timing = ""
                if t.reasoner_ms is not None:
                    parts = [f"looked {t.reasoner_ms}ms"]
                    if t.a_ms is not None:
                        parts.append(f"A {t.a_ms}")
                    if t.b_ms is not None:
                        parts.append(f"B {t.b_ms}")
                    if t.latency_ms is not None:
                        parts.append(f"spoke {t.latency_ms}ms")
                    # A2 — the ordering, printed only when it was actually measured. It is
                    # empty on every harness run by construction (see CoachTurn), so a line
                    # that always said "unknown" would be noise on every transcript.
                    _po = t.prewarm_ordering or {}
                    if _po.get("prewarm_hidden_ms") is not None:
                        parts.append(
                            f"{_po['prewarm_hidden_ms']}ms of the look hidden behind him talking"
                        )
                    elif _po.get("frame_arrived_first") is False:
                        parts.append("he spoke before the photo landed")
                    timing = "  (" + " · ".join(parts) + ")"
                out.append(f"  [PHOTO] {t.verdict_photo}{timing}")
            if t.said:
                out.append(f"USER: {t.said}")
            if t.eura:
                out.append(f"EURA: {t.eura}")
            # A16 — what the user would have SEEN next to that line. Rendered inline so
            # a reviewer reads the card and the sentence together, which is the whole
            # question ("she named a tan blazer; was there a picture of one?").
            for card in t.reference_cards or []:
                if isinstance(card, dict):
                    name = card.get("item_name") or "?"
                    out.append(f"  [CARD] {name}")
                    # X2 — the URLs were captured in run.json and DROPPED from the
                    # human artifact, which made commerce curation — the widest
                    # competitive gap per the voice review — impossible to review
                    # from the thing a reviewer actually opens. A card you cannot
                    # see is a card nobody can judge.
                    # `buy` went with `product_url` on 2026-08-26 — a reference card is an
                    # illustration and has no link to print. The picture is the only URL left,
                    # and it is still printed because a card nobody can see is a card nobody
                    # can judge.
                    url = card.get("image_url")
                    if isinstance(url, str) and url.strip():
                        out.append(f"         img: {url.strip()}")
            # AND WHY THE QUIET TURNS ARE QUIET. Rendered right under the cards so the two are
            # read together: "she named a tan blazer, there was no picture, and the reason was
            # index_miss" is one glance, where before it was a silence and a guess.
            for oc in t.reference_card_outcomes or []:
                if isinstance(oc, dict):
                    phrase = str(oc.get("phrase") or "").strip()
                    out.append(
                        f"  [CARD-GATE] {oc.get('outcome') or '?'}"
                        + (f" · {phrase}" if phrase else "")
                    )
            # THE PRODUCTS SHE ACTUALLY RETURNED, in the artifact a reviewer opens.
            # Same argument as the [CARD] block above and a wider one: a commerce turn's
            # whole content is the list, and the transcript rendered only the sentence
            # about it. `retailer` is printed rather than a bare url because a Google
            # Shopping interstitial and a real store page are the difference between a
            # link that converts and one that dead-ends, and they look identical as text
            # (services/mart/retailer_links.py stamps `retailer_url` only on a resolved one).
            for i, prod in enumerate(t.products or [], 1):
                if not isinstance(prod, dict):
                    continue
                bits = [str(prod.get("brand") or "?"), str(prod.get("price") or "?")]
                if prod.get("source"):
                    bits.append(str(prod["source"]))
                # WHICH LANE SERVED THIS ROW. Branch B blends Catalog survivors with SerpAPI
                # backfill inside ONE result set, so the lane is a property of the row and a
                # per-run note could not be right even in principle. Two people reached opposite
                # conclusions about which lane the first commerce runs measured by reading a flag
                # name and inferring; nobody has to infer now.
                bits.append(
                    _LANE_LABELS.get(
                        str(prod.get("engine") or "").lower(), "lane unknown"
                    )
                )
                out.append(
                    f"  [PRODUCT {i}] {str(prod.get('title') or '?')[:70]}  ({' · '.join(bits)})"
                )
                kind, host = _link_status(prod)
                out.append(
                    f"         buy: {prod.get('product_url') or '?'}"
                    + {
                        "resolved": f"  [store: {host}]",
                        "direct": f"  [store: {host}]",
                        "interstitial": "  [!! GOOGLE INTERSTITIAL — no store link]",
                        "none": "  [!! NO LINK]",
                    }[kind]
                )
                if prod.get("image_url"):
                    out.append(f"         img: {prod['image_url']}")
            # F6 — THE QUERY, PRINTED BEFORE THE GRADE. A reader looking at five knit sweaters
            # on a turn where she said she did not know the look needs to see what was searched
            # before they see how it scored, because the query is the thing that answers whether
            # the veto ran. Printed on any turn that resolved one, including turns that returned
            # nothing.
            if t.shop_query:
                out.append(
                    f"  [SHOP-QUERY] {t.shop_query!r}"
                    + (
                        f" · budget_max {t.shop_budget_max}"
                        if t.shop_budget_max is not None
                        else ""
                    )
                )
            g = t.shop_grade or {}
            if g:
                out.append(
                    f"  [SHOP] count {g.get('count')} · all_image {g.get('all_have_image')} · "
                    f"all_url {g.get('all_have_url')} · budget {_render_in_budget(g)}"
                    + (f" · stash {t.shop_stash}" if t.shop_stash else "")
                )
            # A commerce turn that ran with the gate OFF returned nothing BY CONSTRUCTION.
            # Saying so in the transcript is what stops a reviewer reading a config fact as
            # a product finding — the failure this whole channel exists to prevent.
            if t.shop_enabled is False and (t.intent or "").startswith("shop"):
                out.append(
                    "  [SHOP] gate OFF — no search ran; a deflection here is the flag, not her judgement"
                )
            # A1/A2 — surfaced only when something is wrong, so a clean transcript stays
            # readable and a broken turn cannot be read past.
            rw = t.rewrite or {}
            # A4 (board CAMERA-AND-IMAGE-TESTING) — WHAT SHE ACTUALLY SAID BEFORE THE CHAIN,
            # printed ONLY when it differs from what shipped. On a turn the rewriter left
            # alone this is the same string twice and printing it would double the length of
            # every transcript for no signal; on a turn it changed, this is the whole finding
            # and it belongs next to the line, not in run.json.
            #
            # THE COMPARISON IS THE POINT, not the value. "She says the same thing to every
            # photo" is a PROMPT defect if the model produced one line twice and a REWRITER
            # defect if it produced two and the chain flattened them — opposite fixes, and
            # indistinguishable from the shipped text alone.
            raw = rw.get("resp_raw")
            if (
                isinstance(raw, str)
                and raw.strip()
                and raw.strip() != (t.eura or "").strip()
            ):
                out.append(f"  [RAW] {raw.strip()}")
            # WHICH STAGE CHANGED THE LINE. `note_stage` has recorded this since D4 and the
            # transcript has never rendered it, so five findings that "bottom out here" -- its
            # own docstring names run 5's [LOOK] amputation among them -- have had to be
            # diagnosed without it.
            #
            # THE FOURTH AMPUTATION IS WHY THIS SHIPS NOW. `photo_junk` T2 emitted "Flip the
            # camera on and show me — way faster than describing it." and spoke "Way faster
            # than describing it." Every stage in the chain is wrapped in `protect_the_ask`,
            # and that guard reverts this exact pair when tested directly -- so the culprit
            # could not be identified from the transcript at all. The record existed in
            # `run.json` the whole time and no reader ever saw it.
            #
            # Only rendered when the chain actually changed the text, which `note_stage`
            # already guarantees by skipping no-op stages.
            for _st in (rw.get("stages") or [])[:6]:
                if isinstance(_st, dict) and _st.get("stage"):
                    out.append(
                        f"  [STAGE] {_st.get('stage')}: {str(_st.get('before', ''))[:70]!r} -> {str(_st.get('after', ''))[:70]!r}"
                    )
            if rw.get("malformed_out"):
                out.append(f"  [!! MALFORMED OUTPUT: {rw['malformed_out']}]")
            if rw.get("validity_fires"):
                out.append(
                    f"  [!! {rw['validity_fires']} validity rollback(s) — a banned phrase shipped]"
                )
            for claim in rw.get("owned_purchase_claims") or []:
                out.append(f"  [!! BUY-WHAT-HE-OWNS: {claim}]")
            for phrase in rw.get("mirrored_phrases") or []:
                out.append(f'  [!! MIRRORED AGAIN: "{phrase}"]')
            # Repaired, not shipped — marked with [~] rather than [!!] so a reviewer
            # can tell a defect that reached the user from one that was caught.
            for q in rw.get("repeat_questions") or []:
                out.append(f"  [~ REPEAT ASK CUT: {q}]")
            for r in rw.get("restatements") or []:
                out.append(f"  [~ RESTATED THE OUTFIT: {r}]")
            for e in rw.get("unassembled_endorsements") or []:
                out.append(f"  [!! ENDORSED AN OUTFIT THAT WAS NEVER ASSEMBLED: {e}]")
            # A6/A7 — the state line. Printed only when it says something, so an early
            # turn with nothing recorded doesn't add noise to every transcript.
            cs = t.conversation_state or {}
            summary = cs.get("summary") or {}

            # HOW LOUDLY SHE MAY SAY EACH ONE, on the same line as the fact itself
            # (2026-08-26). `owns` is the flat list and it was the only thing printed, so the
            # artifact could not show what the PROMPT was already suppressing: a heard item at
            # 0.6 renders here identically to a bought item at 0.95, and Goal 2's whole subject
            # is the gap between those two. `owns_hedged` and `owns_unspoken` were computed by
            # `state_summary` the entire time with no reader on this side.
            #
            # The marks are inline rather than three separate buckets because the reviewer's
            # question is per garment — "may she assert this one" — and splitting the line
            # would make him cross-reference three lists to answer it.
            _hedged = {
                str(i).strip()
                for i in (summary.get("owns_hedged") or [])
                if isinstance(i, str)
            }
            _unspoken = {
                str(i).strip()
                for i in (summary.get("owns_unspoken") or [])
                if isinstance(i, str)
            }

            def _owned_line() -> str:
                marked = []
                for name in summary.get("owns") or []:
                    key = str(name).strip()
                    if key in _unspoken:
                        marked.append(f"{name} (silent)")
                    elif key in _hedged:
                        marked.append(f"{name} (hedged)")
                    else:
                        marked.append(str(name))
                return ", ".join(marked)

            bits = [
                f"{label} {_owned_line() if key == 'owns' else ', '.join(summary.get(key) or [])}"
                for label, key in (
                    ("owns", "owns"),
                    ("lacks", "not_owned"),
                    ("rejected", "rejected"),
                    ("to buy", "needs_purchase"),
                    ("unengaged", "unengaged"),
                )
                if summary.get(key)
            ]
            open_occ = cs.get("unresolved_occasions") or []
            if len(cs.get("occasions") or []) > 1:
                bits.append("open: " + (", ".join(open_occ) if open_occ else "none"))
            state_line = "  [STATE] " + " | ".join(bits) if bits else ""
            if state_line and state_line != last_state_line:
                out.append(state_line)
                last_state_line = state_line
            if t.error:
                out.append(f"[turn {t.n} error: {t.error}]")
        return "\n\n".join(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona_id": self.persona_id,
            "user_id": self.user_id,
            "closet": "cold" if self.cold else "warm",
            "scenario": self.scenario,
            "turn_count": len(self.turns),
            "turns": [t.__dict__ for t in self.turns],
            "errors": self.errors,
            "notes": self.notes,
        }


def eura_text(result: Any) -> str:
    """Pull Eura's spoken line out of a send_message result.

    `send_message` puts it at `response`, and `sandbox_coach_status` spreads that
    same turn dict alongside a `status` — so both are covered by one path. This
    still LOOKS for the line rather than hard-coding it, because the shape has
    moved before. Returning "" is honest: the loop then records a turn with no
    reply instead of feeding the persona a stringified dict as if Eura had spoken.
    """
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, TypeError):
            return result.strip()
    if not isinstance(result, dict):
        return ""
    for key in ("spoken", "text", "reply", "response", "message", "eura"):
        v = result.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    for key in ("data", "result", "turn"):
        v = result.get(key)
        if isinstance(v, (dict, str)):
            found = eura_text(v)
            if found:
                return found
    return ""


def seed_args(
    persona: Persona,
    scenario: dict[str, Any] | None = None,
    cold: bool = False,
    decoys: list[str] | None = None,
) -> dict[str, Any]:
    """The profile kwargs for this run — the COLD/WARM decision, made in one place.

    COLD drops `owns` and nothing else. Taste identity, rejections and colours are
    all things a user states in conversation, so a cold closet is not a blank user;
    it is a user whose WARDROBE is unknown. Dropping the rest would be testing
    onboarding, which already has its own harness.

    T3 — `decoys` are REAL preferences that are IRRELEVANT to this run's occasion,
    appended to `known_facts.preferences`. They are the overfitting probe: reaching
    for a remembered preference the occasion does not call for looks exactly like
    good recall unless something irrelevant was planted deliberately. Ignored on a
    COLD run, where there is no memory to overfit to.
    """
    args = persona.to_mcp_dict()
    if cold:
        args.pop("owns", None)
    elif decoys:
        kf = dict(args.get("known_facts") or {})
        existing = kf.get("preferences")
        existing = (
            list(existing)
            if isinstance(existing, list)
            else ([existing] if existing else [])
        )
        kf["preferences"] = existing + list(decoys)
        args["known_facts"] = kf
    for key in ("in_play", "occasion"):
        value = (scenario or {}).get(key)
        if value:
            args[key] = value
    return args


async def run_coach_loop(
    persona: Persona,
    driver: PersonaDriver,
    mcp: MCPClient,
    user_id: str,
    turns: int = 6,
    seeds: list[str] | None = None,
    decoys: list[str] | None = None,
    opener: str = "",
    scenario: dict[str, Any] | None = None,
    cold: bool = False,
    reset_first: bool = True,
    seed_profile: bool = True,
    shop: str = "default",
    shop_async: str = "immediate",
    cards: str = "default",
    images: dict[int, str] | None = None,
    photo_folder: str = "",
    fail_vision: bool = False,
    fail_timeout: tuple[int, ...] = (),
    fail_fork: bool = False,
    camera_mode: bool = False,
    format_checks: dict | None = None,
    out_path: Path | None = None,
    cleanup_after: bool | None = None,
) -> CoachRun:
    """Seed the persona, then let Qwen carry a conversation for N turns.

    `seeds` steer the arc without scripting it — each is passed as direction and
    Qwen phrases the turn itself. That matters beyond realism: the controller
    caches on the transcript, so a repeated literal string would short-circuit the
    pipeline and null the diagnostics.

    `reset_first` defaults on because the controller is cached per user — a second
    run against a live controller answers from the previous seed, and the
    transcript reads like a stylist with a memory rather than a stale fixture.

    `shop` is the build-loop commerce gate, forwarded to `send_message` — "default"
    inherits EURA_SHOP_ENABLED (OFF in main), "on" runs the real product search for the
    whole run, "off" forces the deflection. It is STICKY per test user on the server side
    and cleared by `reset`, so passing it on every turn (rather than once) costs nothing
    and survives a mid-run server restart. Until this argument existed there was no path
    from a run trigger to that gate at all: every EC2 coaching run inherited the env
    default, so a scripted commerce pack measured a deflection and the scorecard read clean.

    `images` PINS A PHOTO TO A TURN NUMBER — `{3: "mens_casual_07.jpg"}` sends that file as
    `verdict_photo` on turn 3 and on no other turn. Pinned rather than briefed, for the reason
    the packs are scripted at all: a free-text instruction to show a photo is a thing Qwen can
    paraphrase away, and four of eight runs in the 2026-08-26 scouting batch tested nothing for
    exactly that reason. It is also the only way to reach the questions this round is about —
    photo at turn 1 cold, photo at turn 3 after context is established, two photos in one
    session, photo then topic change — because those differ ONLY in position.

    `photo_folder` is the Drive folder the filenames live in. A Drive NAME rather than a path
    makes a run reproducible on another machine; `send_message` resolves local-first anyway, so
    a real path still works.

    `shop_async` stays "immediate" — the server then awaits the background search and
    narrates the products INSIDE the turn, so `response` is the narration and not the
    canned bridge. "deferred" is the production-shaped path (narrate on a later turn) and
    makes a five-turn pack unscoreable, because the run usually ends first.
    """
    # H4-style teardown: reset the test user at end of run so each coach loop
    # cleans up after itself instead of leaving an @test.local row for the
    # nightly cron to sweep. Default mirrors `reset_first`: an ONBOARDED run
    # (reset_first=False, seed_profile=False) is deliberately preserving what
    # real onboarding wrote — resetting at the end of that run would wipe the
    # very state under test. Explicit True/False overrides that default.
    if cleanup_after is None:
        cleanup_after = reset_first
    try:
        scenario = scenario or {}
        run = CoachRun(
            persona_id=persona.id, user_id=user_id, cold=cold, scenario=scenario
        )
        seeds = seeds or []
        images = {int(k): str(v) for k, v in (images or {}).items() if str(v).strip()}

        def _persist() -> CoachRun:
            """Write the artifact on EVERY exit, including the aborted ones.

            A run that stops at the prefix check or a failed seed is exactly the run
            someone needs the record of, and the runner has already printed the
            artifact directory by then — an empty one makes a real failure look like
            a crash of the harness itself.
            """
            if out_path:
                out_path.write_text(
                    json.dumps(run.to_dict(), indent=2, default=str), encoding="utf-8"
                )
            return run

        # A PIN PAST THE END OF THE RUN. The pack says "turn 7 carries the photo", the run is six
        # turns, and the batch comes back with a clean scorecard for a test that never showed her
        # anything. An ERROR rather than a note, and checked before the seed: a photo run whose
        # photo never fires is not a run with a caveat, it is a void one, and finding that out
        # after paying for six coaching turns is finding it out too late.
        bad_pins = [n for n in images if n < 1 or n > turns]
        if bad_pins:
            run.errors.append(
                f"image pinned to turn(s) {sorted(bad_pins)} but this run is {turns} turns — "
                f"{', '.join(images[n] for n in sorted(bad_pins))} would never be sent"
            )
            return _persist()

        # `verdict_photo` is a `send_message` argument and `sandbox_coach` has no equivalent, so on
        # the sandbox the kwarg is filtered out and reported in the notes — which is a line at the
        # bottom of an artifact nobody reads until the photo turns come back looking text-only.
        # Said here instead, before anything is spent.
        if images and not getattr(mcp, "SUPPORTS_VERDICT_PHOTO", True):
            run.errors.append(
                f"{type(mcp).__name__} has no verdict_photo argument — a pinned image needs "
                "server='eura' (eura-profile-injection)"
            )
            return _persist()

        prefix = getattr(mcp, "USER_PREFIX", "test_")
        if not user_id.startswith(prefix):
            run.errors.append(
                f"user_id must start with {prefix!r} for {type(mcp).__name__}: {user_id!r}"
            )
            return _persist()

        # The brief and the seed have to describe the same world. Catching the
        # mismatch here beats reading a transcript wondering why she never asked
        # about his closet — or why she asked about one she was handed.
        if seed_profile and bool(getattr(driver, "closet_known", True)) == bool(cold):
            run.notes.append(
                f"driver/seed disagree: persona brief has closet_known="
                f"{getattr(driver, 'closet_known', True)} but the run is "
                f"{'COLD' if cold else 'WARM'}"
            )

        if reset_first:
            try:
                await mcp.reset(user_id)
            except Exception as e:  # noqa: BLE001 — a fresh user has nothing to reset
                run.notes.append(f"reset: {type(e).__name__}: {e}")

        # `seed_profile=False` is the ONBOARDED path: the user was just filled by real onboarding and
        # seeding here would overwrite the very thing under test. Skipping the reset alone is not
        # enough — set_profile writes regardless of what reset did or did not clear.
        if seed_profile:
            try:
                await mcp.set_profile(
                    user_id, seed_args(persona, scenario, cold=cold, decoys=decoys)
                )
            except Exception as e:  # noqa: BLE001
                run.errors.append(f"set_profile: {type(e).__name__}: {e}")
                return _persist()
        else:
            run.notes.append(
                "profile NOT seeded — running against existing user state (onboarded mode)"
            )

        dropped = getattr(mcp, "dropped_profile_keys", None)
        if dropped:
            run.notes.append(f"server ignored profile keys: {', '.join(dropped)}")

        eura_said = ""
        for i in range(1, turns + 1):
            turn = CoachTurn(n=i)
            seed = seeds[i - 1] if i - 1 < len(seeds) else ""
            try:
                if i == 1 and opener:
                    turn.said = opener
                else:
                    turn.said = await driver.next_turn(eura_said, seed=seed)
            except Exception as e:  # noqa: BLE001
                turn.error = f"persona: {type(e).__name__}: {e}"
                run.errors.append(f"turn {i}: {turn.error}")
                run.turns.append(turn)
                break  # no user turn means nothing to send; carrying on would fake it

            try:
                # A3 — the photo pinned to THIS turn number, and no other. `verdict_photo` runs the
                # REAL reasoner on real pixels, unlike `camera_result`, which is scripted text over
                # a stub frame and therefore tests no vision at all.
                # WORKSTREAM B — the format cell for this turn, from the pack. Stamped before the
                # call so it is recorded even if the turn errors: a cell that failed because the
                # turn died is still a cell that did not comply, and dropping it would quietly
                # shrink the denominator.
                if i in (format_checks or {}):
                    turn.format_check = dict((format_checks or {})[i])

                photo_args: dict[str, Any] = {}
                # W1.6 — THE FORK FAILURE IS A TEXT-TURN INJECTION, unlike `fail_vision`. The line
                # it produces is returned from the TEXT sync path (`rating_handlers:1759`, a falsy
                # `_await_text_verdict`), so it is set on every turn rather than only on photo turns
                # -- a photo pack cannot reach that branch at all, which is why the first version of
                # this pack was the wrong shape.
                if fail_fork:
                    photo_args["fail_fork"] = True
                # S7 -- PER TURN, not per run, and deliberately not gated on a photo. The
                # defect it reproduces is a text turn: "i've got a funeral on saturday" met with
                # "Sorry, that's taking longer than expected. Want to try again?". A pack names
                # the turns to fail, so turn 1 can time out and turn 2 be normal -- which is the
                # assertion, not a convenience: the user must never restate the occasion.
                if i in (fail_timeout or ()):
                    photo_args["fail_timeout"] = True
                if i in images:
                    turn.verdict_photo = images[i]
                    photo_args["verdict_photo"] = images[i]
                    if photo_folder:
                        photo_args["photo_folder"] = photo_folder
                    # F2 — a pack may ask for the look to FAIL on its photo turns. The failure is
                    # raised at the same call the real one raises from, so this exercises the guard,
                    # the look_state stamp and the repair rather than a special case.
                    if fail_vision:
                        photo_args["fail_vision"] = True
                    # A0-FIDELITY — land the frame the way PROD lands it, through
                    # receive_invocation_frame, so Camera Mode is on when the intent classifier
                    # runs. Opt-in per pack: the existing photo packs are the Phase D baseline and
                    # keep the old seam. See eura_mcp/server.py's camera_mode branch.
                    if camera_mode:
                        photo_args["camera_mode"] = True
                result = await mcp.send_message(
                    user_id,
                    turn.said,
                    shop=shop,
                    shop_async=shop_async,
                    cards=cards,
                    **photo_args,
                )
                turn.eura = eura_text(result)
                if isinstance(result, dict):
                    bl = result.get("build_loop")
                    turn.build_loop = bl if isinstance(bl, dict) else {}
                    turn.intent = str(result.get("intent") or "")
                    fired = result.get("knowledge_fired")
                    turn.knowledge_fired = (
                        list(fired) if isinstance(fired, list) else []
                    )
                    turn.latency_ms = result.get("latency_ms")
                    # Copied by an explicit key list rather than wholesale: the result dict also carries
                    # prompt excerpts and the full user message, which would bloat every artifact and
                    # bury the signal. A field added to send_message and not added here is invisible —
                    # tests/test_coach_loop.py asserts the set so that cannot happen quietly.
                    turn.reasoned = {
                        k: result.get(k) for k in REASONED_TURN_FIELDS if k in result
                    }
                    rewrite = result.get("rewrite")
                    turn.rewrite = rewrite if isinstance(rewrite, dict) else {}
                    # RENAMED FROM `cards` (2026-08-30). The card GATE is now a parameter of this
                    # function called `cards`, and this local reassigned it inside the same loop --
                    # so turn 1 would have sent the gate and every turn after it would have sent
                    # turn 1's reference-card LIST as the gate value. Caught by reading the grep
                    # output for the new parameter, not by a test, which is why the rename is here
                    # rather than a note.
                    ref_cards = result.get("reference_cards")
                    turn.reference_cards = (
                        ref_cards if isinstance(ref_cards, list) else []
                    )
                    outcomes = result.get("reference_card_outcomes")
                    turn.reference_card_outcomes = (
                        outcomes if isinstance(outcomes, list) else []
                    )
                    cstate = result.get("conversation_state")
                    turn.conversation_state = cstate if isinstance(cstate, dict) else {}
                    sdiff = result.get("state_diff")
                    turn.state_diff = sdiff if isinstance(sdiff, dict) else {}
                    turn.reasoner_error = str(result.get("reasoner_error") or "")
                    turn.read_outcome = str(result.get("read_outcome") or "")
                    cerr = result.get("controller_error")
                    turn.controller_error = cerr if isinstance(cerr, dict) else {}
                    _u = result.get("usage")
                    turn.usage = _u if isinstance(_u, dict) else {}
                    prods = result.get("products")
                    turn.products = prods if isinstance(prods, list) else []
                    grade = result.get("shop_grade")
                    turn.shop_grade = grade if isinstance(grade, dict) else {}
                    turn.shop_stash = str(result.get("shop_stash") or "")
                    turn.shop_enabled = result.get("shop_enabled")
                    turn.shop_query = str(result.get("shop_query") or "")
                    turn.shop_budget_max = result.get("shop_budget_max")
                    verdict = result.get("verdict")
                    turn.verdict = verdict if isinstance(verdict, dict) else {}
                    turn.reasoner_ms = result.get("reasoner_ms")
                    turn.a_ms = result.get("a_ms")
                    turn.b_ms = result.get("b_ms")
                    _ord = result.get("prewarm_ordering")
                    turn.prewarm_ordering = _ord if isinstance(_ord, dict) else {}
                    # A PINNED PHOTO THAT PRODUCED NO VERDICT. The turn was sent with a photo and
                    # came back with no artifact — a resolution failure, a reasoner error, or a
                    # frame that never landed — and the only other trace of it is `verdict_active`
                    # buried in `reasoned`. Silent here means the run reads as "she saw it and had
                    # no opinion", which is a finding about Eura rather than about the harness.
                    if turn.verdict_photo and not turn.verdict:
                        run.notes.append(
                            f"turn {i}: sent {turn.verdict_photo} but the reply carried no verdict"
                        )
                    turn.payload = {
                        k: v for k, v in result.items() if k not in PAYLOAD_SKIP
                    }
                if not turn.eura:
                    # Not fatal, but never silent: an empty reply is what an unread
                    # job handle looks like, and from the transcript alone it is
                    # indistinguishable from Eura genuinely saying nothing.
                    keys = (
                        ", ".join(sorted(result)[:8])
                        if isinstance(result, dict)
                        else type(result).__name__
                    )
                    run.notes.append(
                        f"turn {i}: no spoken line in the reply (keys: {keys})"
                    )
                eura_said = turn.eura
            except Exception as e:  # noqa: BLE001
                turn.error = f"eura: {type(e).__name__}: {e}"
                run.errors.append(f"turn {i}: {turn.error}")
            run.turns.append(turn)

        # Said ONCE for the run rather than per turn: a forwarded flag this server does not
        # have is a wiring fact, and repeating it six times buries the notes it sits in.
        dropped_turn = getattr(mcp, "dropped_turn_keys", None)
        if dropped_turn:
            run.notes.append(
                f"server ignored turn args: {', '.join(dropped_turn)} "
                f"(not in {type(mcp).__name__}'s send_message)"
            )

        # The pooled controller holds ONE fixed session_id and distill uses ON
        # CONFLICT DO NOTHING, so without eviction only the first session of a batch
        # ever distils. Same rule orchestrator.py encodes for scenario runs.
        try:
            await mcp.end_session(user_id)
        except Exception as e:  # noqa: BLE001 — advisory; the transcript is already captured
            run.notes.append(f"end_session: {type(e).__name__}: {e}")

        return _persist()
    finally:
        if cleanup_after:
            try:
                await mcp.reset(user_id)
            except Exception as e:  # noqa: BLE001 — advisory; run artifact already persisted
                run.notes.append(f"cleanup_after: {type(e).__name__}: {e}")
            _persist()
