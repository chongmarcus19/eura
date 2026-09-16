"""Session state management for Mira controller.
Tracks conversation context, recent actions, and temporary data.
"""

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum

logger = logging.getLogger(__name__)

# How long a camera read stays fresh enough to feed coaching (get_fresh_cv_context). Longer than
# the 30s rate-me frame gate — an outfit persists across a normal back-and-forth about it — but
# short enough that a look seen early doesn't get referenced a whole session later. A new
# invocation frame resets the clock; session timeout clears it entirely.
CV_CONTEXT_MAX_AGE_SECONDS = 120


class ConversationFlow(Enum):
    """
    Tracks which multi-turn conversation flow is active.

    Used to understand context for follow-up requests:
    - Something different in GENERATION flow means regenerate outfit
    - Add it in RATING flow means add rated items to closet
    - The second one in SEARCH flow means select suggestion number 2
    """

    IDLE = "idle"  # No active flow, fresh request
    RATING = "rating"  # User just got outfit rated
    GENERATION = "generation"  # User is building/refining outfit
    ADDITION = "addition"  # User is adding item(s) to closet
    SEARCH = "search"  # User is browsing complementary items


@dataclass
class SessionState:
    """
    Maintains conversation state across multiple requests.

    Stores temporary context like recent ratings, suggestions, and camera frames.
    This enables natural follow-up conversations like:
    - Tell me more about that hoodie
    - Add it to my closet
    - What would you change
    """

    # Session identifiers
    user_id: str
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    # Session activity tracking
    last_activity: datetime = field(default_factory=datetime.now)
    """Timestamp of last user interaction (for timeout detection)"""

    last_request_hash: str | None = None
    """Hash of last request (for duplicate detection)"""

    shop_budget_max: float | None = None
    """Session-scoped shopping budget (board #4 Fix B). Set when a user states a budget in
    a shop utterance ("150 max"); carried to later shop turns ("find me some") so the cap
    still applies. Session-only — NEVER persisted to known_facts/DB. Reset on session
    timeout via clear_temporary_state()."""

    shop_search_empty: bool = False
    """Whether the most recent shop turn ended with zero products after all search attempts
    (board commerce P2/P3). Reset to False at the START of every shop turn, set True only at
    the empty determination site (sync handler + async _narrate_pending_shop). The coaching
    context surfaces it so the narration prompt can address an empty result. Session-only."""

    shop_result_misses: dict = field(default_factory=dict)
    """What the most recent shop search could NOT satisfy — `{"colour": "red", "materials":
    ["lambswool"], "subtype": "crewneck"}`, or {} when everything she asked for was met.

    Same discipline as `shop_search_empty` above: reset at the START of every shop turn, written
    only at the determination site, cleared by `clear_temporary_state`. It exists so the narrator
    can LEAD with the miss in one clause instead of apologising after the picks — she was already
    noticing the mismatch on her own ("Heads up, none of these are technically hoodies") and had no
    way to do anything about it. Session-only."""

    shop_brand_unreachable: str | None = None
    """The brand the user NAMED when not one returned product could be attributed to it.

    Distinct from `shop_search_empty`: the search worked, it just did not reach the brand asked
    for. Set by the narrator when it ships that search's closest picks (cards stamped
    `closest_to_brand`), so a truthy value means the cards on screen are stand-ins. Session-only."""

    shop_product_count: int = 3
    """How many products the most recent shop turn intends to narrate (board commerce P4).
    Default 3 (Eura's curated 2-3 range); set to an explicit user-requested count (1-5) when
    the user asks for a specific number ("find me 5 options"). >5 requests stay at 3 (Eura
    pushes back rather than dumping a list). Surfaced in the coaching context. Session-only."""

    shop_pending_item: str | None = None
    """Second garment from a multi-item shop request (board Problem 5), held as the FULL
    segment phrase ("some slim chinos", not "chino") so its style adjectives survive to the
    second search. Set when _handle_shop_for_item detects two garments in one utterance;
    consumed/cleared on the next user turn after the offer is spoken. Session-only."""

    shop_pending_offered: bool = False
    """Whether the "want me to find <pending> too?" offer has been narrated (board Problem 5).
    Gates the one-turn TTL across the async narration gap — the pending item is only fired or
    dropped on the first user turn AFTER the offer is actually spoken. Session-only."""

    social_cooldown_turns: int = 0
    """Turns remaining on which Eura must NOT offer to find anything (Phase 3, social mode).

    Set when the user makes a social bid or declines a live shop offer. The proactive-offer
    mandate in `commerce_active` renders on EVERY coaching turn — prod 2026-08-31: "I love you"
    got "Love you too, now let's find you some shorts", "No." got shorts again, and it took a
    third turn ("No, I want to talk to you a little") to be heard, while the affect stream had
    been reading uncomfortable the whole time.

    A COUNTER, not a flag, because one turn is not enough: the real sequence needed two. Decays
    at the top of each turn; session-only, so it does not persist across sessions (a standing
    "don't sell to me" belongs in the Taste Ledger, not here — see the plan's deferred item)."""

    shop_cards_already_shown: bool = False
    """The picks reached the phone before she narrated them (EURA_SHOP_PUSH_ON_COMPLETE).

    A cold search can finish long before the user speaks again, so by narration time he may have
    been looking at the cards for a minute. "Found a few" describes an arrival that already
    happened; this flag lets the narration refer BACK to them instead. Session-only."""

    shop_result_unverified: dict = field(default_factory=dict)
    """Stated measurements the returned listings did not state (Phase 6). "I could not confirm a
    5-inch inseam from these listings" — a fact about the LISTINGS, kept separate from
    `shop_result_misses`, which is a fact about the shelf ("nothing is red")."""

    shop_awaiting_item: bool = False
    """She just asked "what are you hunting for?" and is waiting for the answer (board id 8 P5).

    Set at the shop handler's deflect, consumed on the NEXT classification (one-turn TTL, cleared
    where the snapshot is built). It exists because the answer to that question is usually a bare
    noun phrase — "Just tops", "the Sporty and Rich stuff" — which the LLM classifier reads as
    coaching (`suggest_improvements`) rather than as the reply to the question she just asked. The
    deflect was a dead end without it: she asks what they're hunting for, they tell her, and the
    answer routes somewhere else. Session-only."""

    consecutive_doubt_probes: int = 0
    """D4 — how many turns in a row she has answered with a question and called nothing.

    `d171d8f3` did it three times in one session over a photo she had a complete read of the whole
    time; the repeat-ask cut caught only the third, because it compares against the immediately
    preceding ask and two coaching turns sat in between. ONE probe is correct and must survive --
    asking what is bothering him is the difference between coaching and guessing. It is the second
    consecutive one, with no verdict in between, that hands the work back.

    Incremented at the ship seam when the turn is a bare probe, reset to zero on any turn that is
    not, and reset when a new frame arrives -- a new photo is a new question.
    """

    shop_pick_clarified: bool = False
    """C2 — a purchase deictic has already been asked about once this stash.

    The rule that resolves "send me the link" against the shown picks asks ONE question when it
    genuinely cannot tell which product is meant. This is what stops it asking twice: a user who
    answers a clarification and still does not resolve needs a link, not a second question, so the
    second pass fails open onto the pre-existing behaviour. Reset wherever `last_shop_products` is
    rewritten -- a new stash is a new referent and the old ask does not carry over.
    """

    last_shop_products: list[dict] = field(default_factory=list)
    """Compact stash (title/brand/source/price/product_url) of the picks narrated on the most
    recent NON-EMPTY shop turn (board Problem 7 — purchase facilitation). Two jobs: (1) gates the
    classifier's purchase-facilitation fast-path so "how do I buy it" / "where can I get that"
    routes to general_chat instead of firing a NEW search; (2) seeds the coaching context so Eura
    reads back the retailer + price deterministically (not from trimmable history) and resolves
    anaphora like "the first one". Cleared FIRE-TIME at the start of every shop turn (so the
    async-bridge window reads empty — old picks gone, new not yet arrived), on an empty search,
    and on session reset. Session-only, NEVER persisted. Kept armed across coaching turns until
    the next search overwrites it — no one-turn TTL (purchase intent is anaphoric to the picks)."""

    recent_card_images: list[list[str]] = field(default_factory=list)
    """The pictures already shown as reference cards, most recent turn LAST, one inner list per
    carding turn and at most `CARD_MEMORY_TURNS` of them (services/mart/reference_card.py).

    There was no card memory on session state at all until 2026-08-26, and the 20-run batch
    found the consequence: the same photograph three turns running. The gate is per-turn by
    construction — `resolve_reference_cards` sees one reply — so nothing could have known.

    Identity is the IMAGE URL rather than a product id, because the image is the only thing the
    user actually sees now that the card carries no brand and no link: two different SKUs with
    the same press photo ARE the same card to him, and the same SKU under a different photo is
    not a repeat.

    A repeat DEMOTES the row rather than silencing the garment — the next-best row for the same
    phrase is carded instead, and only an exhausted shelf produces nothing. Session-only, never
    persisted; cleared with the rest of the temporary state."""

    last_carded_phrases: list[str] = field(default_factory=list)
    """C2 — the garment phrases she last illustrated with cards, as a referent for a deictic.

    THE OPEN HALF OF C2, MEASURED IN PRODUCTION (2026-09-01) AND IN THE HARNESS 3 OF 3:

        EURA: [five streetwear cards]
        USER: Can you find me some pieces like this?
        EURA: What are you hunting for? Name the piece and I'll pull some options.

    The referent was on screen and one turn old. `shop_for_item` already resolves a deictic
    against the shop context, but that path needs `last_shop_query` -- a PRIOR SEARCH -- and this
    case has none: the cards came out of a coaching turn. Neither existing fallback reaches it,
    which is exactly what the handoff said and why it needed a referent source that did not exist.

    PHRASES, NOT IMAGES. `recent_card_images` above is keyed on the picture because the picture is
    what he sees and what a repeat is measured against. A referent needs the WORDS -- "graphic
    tee, jeans, cargos" is searchable and a Shopify CDN URL is not -- so this is a second field
    rather than a widening of that one.

    Written wherever the cards are, and only on a turn that actually carded: an empty strip leaves
    the previous referent standing, because a coaching turn with no illustration does not mean the
    last one stopped being what he is pointing at. Session-only, never persisted."""

    last_shop_queries: list[str] = field(default_factory=list)
    """EVERY query the most recent shop turn searched, primary first (the search planner can run up
    to three for a multi-item or broad ask). `last_shop_query` stays the primary for its existing
    readers; the planner reads this list so a "cheaper" / "show me more" refines what was actually
    searched. Session-only."""

    shop_plan_interpretation: str = ""
    """The planner's one-line reading of THIS shop turn, set only when it searched a different item
    than the garment word the user used ("cover for the beach" -> linen camp shirt). The narrator
    may say it in one clause. Reset at the start of every shop turn. Session-only."""

    last_shop_query: str | None = None
    """The cleaned garment phrase of the most recent NON-EMPTY shop turn (board R3 P2). Written
    at narration (alongside last_shop_products) so only successful searches carry forward, and
    read on the next turn to resolve an adjustment ("cheaper", "in olive", "show me more") by
    MODIFYING this prior query instead of re-extracting from a context-less utterance. Fuses
    type + modifiers + brands in one string; budget carries separately via shop_budget_max,
    gender is recomputed each turn. NOT cleared fire-time (unlike last_shop_products) — it must
    survive so the current turn can read it at query-build. Session-only, NEVER persisted."""

    turns_elapsed: int = 0
    """Monotonic count of completed exchanges. NOT `len(conversation_history)`, which is
    truncated to the last 5 (`add_to_history`) and therefore saturates — the defect behind
    both the shuffled distillation transcript and the missing shop-context recency bound.
    Session-only; incremented in `add_to_history`, reset with the rest of the temporary state."""

    quality_counters: dict[str, int] = field(default_factory=dict)
    """Per-session quality tallies, flushed to `session_activity` by the per-turn upsert.

    IN MEMORY BECAUSE THE WRITE ALREADY EXISTS. `_log_raw_session_turn` upserts this
    session's row once per turn (migration 071); carrying these along costs no extra
    round-trip and no new call site on the turn path. Bumping is `note_quality`, which
    never raises — an observation about a turn must not cost the turn.

    Keys are the `session_activity` column names: canned_turns, reasoner_completions,
    reasoner_failures, reconnect_count, total_latency_ms. Absent means zero.

    Session-only, like everything else here. The DB row is the durable copy, and it is
    written every turn, so a lost process loses at most the final turn's tally."""

    last_shop_turn: int | None = None
    """`turns_elapsed` at the most recent successful shop narration. Written beside
    `last_shop_query`; read only through `shop_context_fresh`."""

    last_shop_at: float | None = None
    """Wall clock (`time.time()`) at the most recent successful shop narration. Paired with
    `last_shop_turn` because the two failure shapes are different: a long silence inside a
    short turn count is as stale as a long turn count, and neither bound catches the other."""

    last_shop_aesthetic: str | None = None
    """The aesthetic key ("streetwear", "gorpcore") the user last named for a shop turn, so it
    survives to the searches that follow (prod 2026-09-01: he said "streetwear" on turn 1 and
    searched on turns 2-5; `apply_aesthetic_vocab` reads only the CURRENT utterance, so every
    later search ran unstyled and returned merino travel hoodies).

    NEVER written from a NEGATED mention — "this isn't really streetwear" names the aesthetic he
    WANTS, not one to adopt or discard, and a naive detect-and-replace would have set it from a
    rejection. See `controller/shop_correction.py`. Session-only."""

    shop_negative_attributes: list[str] = field(default_factory=list)
    """Concrete words from the rejected result set's TITLES — "merino", "travel", "bamboo".

    The companion to `shop_negative_terms`. That one carries taste DIRECTIONS and needs the brand
    graph to resolve them; measured against the prod session, none of the six brands that actually
    shipped are in the graph, so it resolves to nothing on open-web results. These come off the
    titles instead and ride the existing `dislikes` title filter, which is the only half of the
    rejection with anything in it today. Session-only."""

    shop_negative_terms: list[str] = field(default_factory=list)
    """Taste directions the returned products carried that the user just rejected — the `away`
    signal for `mart_signals`. Derived from what came BACK (`last_shop_products`), never from the
    utterance: in every observed correction shape ("that isn't X", "I just want X", "only X") the
    named term is what he WANTS, and feeding it to `away` would demote exactly the brands he is
    asking for. Session-only; also emitted into `soft_rejections` at distillation so the rejection
    outlives the session."""

    last_shop_result_sig: str | None = None
    """Identity of the product set the user has ALREADY SEEN on screen (2026-08-27).

    `shop_live` T2: he asked "the second one's closer to what i had in mind, why that one over
    the others" — a question ABOUT the picks — and got the identical five products drawn again
    underneath the answer. Cross-turn dedup covered reference cards and nothing covered
    product results, so the strip repainted itself on a turn that added no new information.

    A SIGNATURE RATHER THAN THE ROWS, and NOT cleared fire-time — the same reason
    `last_shop_query` is not. `last_shop_products` is wiped at the start of every shop turn so
    the async-bridge window reads empty, which means by narration time there is nothing left to
    compare against. This survives, so the narrator can ask "has he seen exactly this before".

    Suppresses the DISPLAY only. She still narrates the picks, and `last_shop_products` still
    carries them for anaphora ("the first one") and purchase routing — the user keeps every
    capability, he just does not get the same five cards painted twice. Session-only."""

    # ============================================
    # CONVERSATION MEMORY
    # ============================================

    current_frame: bytes | None = None
    #: A2 — monotonic stamps for the ORDERING question (board #2 amendment 1): does the
    #: invocation frame arrive before or after the utterance the verdict answers, and what
    #: fraction of the prewarm is hidden behind the user speaking?
    #:
    #: NEITHER SIDE OF THAT QUESTION HAS EVER BEEN MEASURED. The round's headline latency
    #: number treats `looked` and `spoke` as serial; the plan asserted they overlap. Both
    #: were assumptions, and the topology baseline everyone cites measures phase DURATIONS,
    #: not ordering. These three numbers are what settles it, and until they land neither
    #: "13.8s is the wait" nor "the vision path is not the problem" is a finding.
    frame_arrived_at: float | None = None
    prewarm_completed_at: float | None = None
    #: W1 — WHAT THE LAST LOOK ACTUALLY GAVE US (controller/look_state.LookState, as its
    #: string value). None means no look has been attempted this session.
    #:
    #: THE POINT IS THAT FAILURE IS A STATE RATHER THAN AN ABSENCE. Before this, "the look
    #: failed" and "the look has not finished yet" were the same thing — an absent verdict —
    #: and an absent verdict falls back to the prod scorer, which never raises and returns a
    #: confident negative on error. A failed read became an opinion.
    look_state: str | None = None
    #: F9 — the garment the conversation is currently ABOUT, carried across turns so a
    #: follow-up that names an aspect and no garment ("and what about sleeve length") inherits
    #: it. NOT cleared with the frame, unlike `look_state`: the subject of a conversation
    #: outlives any one photo, and clearing it on a new frame is how the inheritance would go
    #: dark on exactly the multi-turn shapes it exists for.
    last_garment_subject: str | None = None
    #: F7 — the frame hash a verdict-derived CLAIM was last voiced about. Distinct from the
    #: verdict's own hash: the verdict may be recomputed, superseded or never spoken, and what
    #: this answers is "has she already given a read on these pixels". A new visual claim needs
    #: a hash NEWER than this one, or the language asserting a new capture is the only thing
    #: that changed.
    last_claimed_frame_hash: str | None = None
    #: A2 (Phase G, wave 1) — WHICH FRAME, IN ORDER, THE LAST CLAIM WAS ABOUT.
    #:
    #: THE HASH CANNOT ANSWER THIS AND THAT IS WHY THIS FIELD EXISTS. `last_claimed_frame_hash`
    #: gives IDENTITY, not SEQUENCE: md5 has no ordering, so "is the current frame NEWER than the
    #: one she last spoke about" is not a question the hash can be asked. Comparing hashes for
    #: inequality is a weaker and different guarantee — it cannot tell a new frame from an older
    #: one arriving again, which is exactly the case a comparison turn creates.
    #:
    #: The value is `camera_frames_seen` at the moment of the claim. That counter already
    #: increments on every frame the session receives; the gap was that nothing stamped it onto a
    #: claim, so there was no way to ask whether a second look had actually landed.
    #:
    #: None means she has never voiced a verdict-derived claim, which is NOT the same as zero.
    last_claimed_frame_seq: int | None = None
    #: A1 (Phase G, wave 1) — THE LAST CAMERA-STATE LINE SPOKEN, AND THE FRAME COUNT WHEN IT WAS.
    #:
    #: A deterministic repair with no repeat guard becomes a loop, and one fire measured it. With
    #: the routing fixed, `photo_two_question_compare` said "I've got one look, not two" on turn 1
    #: — correct — AND AGAIN ON TURN 2, over "would either work for a wedding, or are both too
    #: casual", which she can answer from one look plus his closet and DID answer in the box wave.
    #:
    #: Re-reporting an evidence state that has not changed is noise, and refusing a question she
    #: could answer is the worse of the two errors — the direction `scope_covers` already chose.
    #: So a camera-state line is spoken ONCE PER EVIDENCE STATE: the same line does not repeat
    #: until a new frame arrives and the count moves.
    last_camera_state_line: str | None = None
    last_camera_state_seq: int | None = None
    #: HUMAN-1 (ruled 2026-08-28) — HOW MANY FRAMES SHE HAS ACTUALLY SEEN THIS SESSION.
    #:
    #: `_has_body_facts` has read this since it was written and nothing ever set it, so its
    #: third clause has been inert for the life of the feature. Wiring it is a PRODUCT decision
    #: rather than a cleanup, which is why it was reported and left: once she has seen him, a
    #: claim about how a garment sits on his frame is grounded, and the body arm of Rule 3.1
    #: goes dark on photo turns as a direct consequence.
    #:
    #: Marcus ruled: wire it, and add a derogatory-body guard that stays live regardless of
    #: camera state. Seeing him licenses "that length hits you right at the waist". It does not
    #: license a negative claim about his body.
    camera_frames_seen: int = 0
    #: THE TURN NUMBER `raw_session_logs` GETS IS `turns_elapsed`, ONE SCREEN UP, and this note
    #: is what is left of a field that turned out not to be needed.
    #:
    #: The writer used `len(conversation_history)`, and `add_to_history` trims that list to the
    #: last 5 -- so it counted 1, 2, 3, 4, 5, 5, 5, 5 ... and distillation, which reads its
    #: transcript back ordered by that column, was handed a SHUFFLED one. Measured on the session
    #: in the handoff (`cf0e6255`, ten turns, seven numbered 5): same rows, same prompt, same
    #: model, three reps each -- `items_worn` 0/0/0 on the shipped order and 3/3/3
    #: chronologically. The production zero, reproduced and then removed.
    #:
    #: I ADDED A COUNTER FOR THIS AND `turns_elapsed` ALREADY EXISTED. Both fixes met in a rebase;
    #: the one that reuses the counter already on this class is the one that shipped, and a second
    #: field counting the same turns would have been the next thing to drift.
    #: HUMAN-1 is TURN-SCOPED, and `camera_frames_seen` alone cannot express that. The ruling is
    #: "live on non-photo turns, dark on PHOTO TURNS" — the licence is that she can see him NOW,
    #: not that she saw him once this session. A session-lifetime counter would take the arm dark
    #: for every text turn after the first photo, which is the gap the arm exists to close.
    #:
    #: Set when a frame lands, cleared when the turn that consumed it completes.
    frame_seen_this_turn: bool = False
    #: W3 — has she already said goodbye this session? A farewell repeated on a later turn is
    #: the defect `photo_cold` recorded: closure fired at turn 3 and the identical line fired
    #: again at turn 4, in answer to a new question. Session-lived, cleared with the session.
    sent_off_this_session: bool = False
    """Latest camera frame for outfit rating"""

    frame_timestamp: datetime | None = None
    """When the frame arrived. OBSERVABILITY ONLY since board #497 — the frame does NOT age out on
    it (see is_frame_stale). Kept so a stale-read audit can say how old the photo actually was."""

    frame_provenance: str | None = None
    """How the current frame got here: "camera" (an invocation the user tapped through) or
    "attachment" (a photo attached on the text door). Board #497 asked for it alongside killing the
    30s timer: the LIFETIME rule is now the same for both, so this is not a gate — it is the thing
    that makes a wrong-photo incident readable after the fact, and the hook if the two ever do need
    to differ."""

    latest_cv_context: dict | None = None
    """What the camera saw on the body, from the last invocation frame ({items, closet_matches,
    cold_identified}). Set by the closet-ingest read (controller/closet_ingest) when an invocation
    frame arrives on the WS, and read by the NEXT coaching turn via get_fresh_cv_context() so Eura
    references the outfit. None = Voice Mode / no recent camera read (renders "nothing")."""

    cv_context_timestamp: datetime | None = None
    """When latest_cv_context was captured — coaching only uses it while it's fresh (see
    get_fresh_cv_context), so a look she saw early doesn't get styled against a whole session later."""

    frame_subject: str | None = None
    """One short phrase for what the photo in hand SHOWS ("white and navy USA basketball jersey"),
    from the cheap one-call vision read (ImageProcessingMixin.frame_subject). The THIRD artifact
    derived from a frame, alongside latest_cv_context and latest_verdict, and deliberately separate
    from both: cv_context is the closet ingest's segmented read (voice-only, lands a turn LATE), and
    the verdict is the ~42s reasoner the text door declines outright. This one is ~3s and answers a
    narrower question — "what is he showing me" — for a coaching turn that needs to say something
    about it NOW."""

    frame_subject_hash: str | None = None
    """Fingerprint of the photo frame_subject describes. Same discipline as
    latest_verdict_frame_hash: the description travels with the identity of its photo, so a read of
    the PREVIOUS outfit can never answer about this one. None when the writer had no hash — in which
    case nothing is stored at all (see set_frame_subject)."""

    latest_verdict: dict | None = None
    """The reasoner's verdict artifact (full VerdictArtifact dict) for the outfit currently in
    play, or None. Feeds the coaching FORK via _build_coaching_context -> coaching_context["verdict"]
    (board #381). SESSION-LIVED, deliberately NOT aged at CV_CONTEXT_MAX_AGE_SECONDS: the turn-5
    "should I wear the boots instead" case is exactly a turn where cv_context has aged to None but
    the verdict must still be present, so a freshness window would delete it right when it's needed.
    Superseded by a new camera read (a fresh perception -> fresh verdict via set_verdict), cleared on
    session timeout (clear_temporary_state). Never a partial: B failure yields None (fail-loud)."""

    verdict_timestamp: datetime | None = None
    """When latest_verdict was captured. Observability only — the verdict does NOT age out on this
    (unlike cv_context_timestamp). Kept so a stale-perception audit can compare it to the read."""

    latest_verdict_frame_hash: str | None = None
    """Fingerprint of the PHOTO latest_verdict was computed for (board #484 Q1). The verdict is
    session-lived and invalidated by explicit signal, so its identity has to travel with it: the
    narrator compares this to the frame it is actually looking at and refuses a verdict computed for
    a different photo. Superseding at every door closes the reachable INSTANCES of that bug; this
    closes the CLASS, so a future path that sets a frame without superseding degrades to prod
    instead of voicing the wrong outfit's read. None when the writer had no frame (the eura_mcp
    harness seam, inject_verdict) — see _verdict_matches_frame for why that is allowed."""

    last_rating: dict | None = None
    """
    Most recent outfit rating result.
    Used for follow-ups like "add it to closet", "what would you change?"
    
    Structure: {
        'score': float,
        'reasoning': str,
        'strengths': List[str],
        'improvements': List[str],
        'frame_data': bytes
    }
    """

    last_suggested_outfit: dict | None = None
    """
    Most recent outfit generation result.
    Used for follow-ups like "tell me more", "show alternatives"
    
    Structure: {
        'outfit_id': str,
        'items': List[Dict],
        'score': float,
        'reasoning': str,
        'tones': str
    }
    """

    last_generation_candidates: dict = field(default_factory=dict)
    """Per-slot candidate pool from last generation, for fast refinement/rejection.
    Structure: {slot_name: [{'item_id': str, 'category': str, 'composite_score': float, ...}, ...]}
    ~42KB. Cleared on full regeneration.
    """

    fast_refine_count: int = 0
    """Consecutive fast-refinement count. Falls through to full regen after 3.
    Reset to 0 on full regeneration.
    """

    last_suggested_items: list[dict] = field(default_factory=list)
    """
    Most recent complementary item suggestions.
    Used for follow-ups like "tell me about the first one"
    
    Structure: [
        {
            'item_id': str,
            'category': str,
            'similarity': float,
            'tone_compatible': bool
        },
        ...
    ]
    """

    reference_images: list[dict] = field(default_factory=list)
    """
    Reference images uploaded for comparison/inspiration.
    Stored IN MEMORY for this session only (not saved to database).
    Cleared when session ends or times out.
    
    Use cases:
    - Pinterest inspiration boards
    - Outfit photos for comparison
    - Destination photos for vibe matching
    - Color palettes and mood boards
    
    Structure: [
        {
            'data': bytes,                    # Raw image data
            'type': str,                      # 'outfit', 'item', 'inspiration', 'location', 'unknown'
            'confidence': float,              # 0.0-1.0 classification confidence
            'usable_for': List[str],          # ['outfit_comparison', 'color_extraction', 'vibe_matching', 'trip_planning']
            'description': str,               # Brief description of image content
            'uploaded_at': datetime           # When it was uploaded
        },
        ...
    ]
    
    Max 5 references (oldest removed automatically)
    """

    MAX_REFERENCES = 5
    """Maximum number of reference images to keep in memory"""

    # ============================================
    # USER CONTEXT & PREFERENCES
    # ============================================

    context: dict = field(
        default_factory=lambda: {
            "occasion": "casual",
            "calendar_season": "current",
            "weather": "mild",
            "location": "home",
        }
    )
    """Default context for requests when user does not specify"""

    # ============================================
    # CLARIFICATION STATE (Smart Questions)
    # ============================================

    pending_clarification: str | None = None
    """
    Field we are waiting for user to clarify.
    Values: 'occasion', 'formality', 'weather', or None
    """

    original_request: str | None = None
    """
    Original user request that triggered clarification.
    Stored so we can complete it after getting the answer.
    """

    clarification_context: dict = field(default_factory=dict)
    """
    Partial parameters already extracted from the original request.
    We add clarified values here before processing.
    """

    # ============================================
    # DUPLICATE DETECTION STATE
    # ============================================

    pending_duplicate_confirmation: dict | None = None
    """
    Stores pending duplicate item info when user tries to add a near-duplicate.
    Set when duplicate detected, cleared when user confirms/denies.
    
    Structure: {
        'existing_item': {...},      # The existing item in closet
        'new_item_data': {...},      # Processed data for the new item
        'similarity': float,         # How similar (0.92+)
        'frame_bytes': bytes         # The original frame for re-processing
    }
    """

    conversation_history: list[dict] = field(default_factory=list)
    """
    Recent conversation exchanges for context.
    Limited to last 5 exchanges to avoid memory bloat.
    
    Structure: [
        {
            'user': str,
            'mira': str,
            'timestamp': datetime,
            'intents': List[str]
        },
        ...
    ]
    """

    # Note: reference_images defined above in CONVERSATION MEMORY section
    # MAX_REFERENCES = 5 defined there as well

    # ============================================
    # CONVERSATION FLOW STATE
    # ============================================

    current_flow: ConversationFlow = field(default=ConversationFlow.IDLE)
    """
    Which conversation flow is currently active.
    Set by handlers when they process a request.
    Used by intent classifier for better context understanding.
    """

    flow_start_time: datetime | None = None
    """When the current flow started (for timeout detection)"""

    generation_history: list[dict] = field(default_factory=list)
    """
    History of outfit suggestions in current GENERATION flow.
    Enables "go back to the first one" and tracks rejected items.
    
    Structure: [
        {
            'outfit': Dict,           # The suggested outfit
            'params': Dict,           # Parameters used (occasion, formality, etc)
            'timestamp': datetime,    # When suggested
            'rejected': bool,         # User said no to this
            'rejected_items': List[str]  # Specific item IDs rejected
        },
        ...
    ]
    
    Cleared when flow changes to non-GENERATION.
    """

    MAX_GENERATION_HISTORY: int = field(default=5, init=False)
    """Maximum outfit suggestions to keep in history"""

    active_created_look: dict | None = None
    """The current first-class create-outfit result and its resolved visual slots."""

    created_look_history: list[dict] = field(default_factory=list)
    """Last five first-class created looks, used for basic regeneration continuity."""

    pending_create_outfit_request: str | None = None
    """Original broad request while Eura waits for her one occasion/direction answer."""

    locked_items: list[str] = field(default_factory=list)
    """
    Item IDs the user wants to keep in the outfit during regeneration.
    Set by "keep the pants, change everything else" type requests.
    Cleared when flow resets to IDLE.
    """

    item_swap_history: list[dict] = field(default_factory=list)
    """
    Per-item change log enabling undo of individual swaps.
    Structure: [
        {
            'category': str,         # e.g. 'top'
            'old_item_id': str,      # Item that was replaced
            'new_item_id': str,      # Item that replaced it
            'old_item_name': str,    # For natural language ("the blue Oxford")
            'new_item_name': str,
            'timestamp': datetime,
        },
        ...
    ]
    """

    MAX_SWAP_HISTORY: int = field(default=10, init=False)
    """Maximum item swaps to keep for undo"""

    redo_stack: list[dict] = field(default_factory=list)
    """
    Stack of undone swaps available for redo.
    Pushed when an undo occurs, popped on redo.
    Cleared when a new (non-undo) swap is recorded.
    """

    # ============================================
    # OUTCOME TRACKING STATE
    # ============================================

    awaiting_outcome: bool = False
    """
    Set True after outfit presentation. Checked on every input before
    intent classification. Cleared after outcome received OR 3 turns pass.
    """

    awaiting_outcome_turns: int = 0
    """Turns elapsed since outcome was requested. Clears awaiting_outcome at 3."""

    awaiting_outcome_outfit_id: str | None = None
    """The outfit_id we're awaiting outcome for."""

    # --- Taste observation tracking (task 1.22) ---
    surfaced_observations: set = field(default_factory=set)
    """Tracks which taste observations have been shown this session. Max 1 per session."""

    last_outcome: str | None = None
    """Most recent outfit outcome: 'wore', 'saved', 'rejected', 'tweaked'. Set by outcome handler."""

    # --- Camera invocation (Eura asking to LOOK) ---
    camera_invoked: bool = False
    """Did Eura ask to open the camera on THIS turn? Set by the controller when it strips her
    [LOOK] marker; read by the transport (hume.py) to push the open-camera signal to the phone.
    Per-turn — cleared at the start of every turn, never sticky."""

    camera_available: bool = True
    """Can the phone open the camera at all? False once it reports the permission was denied.
    Eura has no other way to know, and offering a look that can't happen makes her look broken —
    so her prompt drops the capability entirely while this is False. Reset if permission is later
    granted: a user who changes their mind shouldn't be permanently silenced."""

    camera_declined: bool = False
    # A10 — has she asked to look at all this session? "Max one camera invite per
    # session" is an acceptance criterion and nothing enforced it; `camera_invoked` is
    # per-TURN and cleared at the top of every request, so it cannot answer this.
    camera_invited_this_session: bool = False
    """Has the user turned down a look this session — said no, or opened the camera and closed it
    without showing her? The SILENT no matters as much as the spoken one: without this she'd have
    no idea the camera was dismissed and would cheerfully ask again. Her prompt reads it and backs
    off."""

    camera_open: bool = False
    """Is the camera on screen RIGHT NOW? Only the phone knows, so only the phone can say.

    Without this the backend is blind to its own effect: it pushes an invoke, has no idea whether a
    camera appeared, and will happily push another into an already-open camera. That is exactly what
    shipped — Hume split one utterance into two turns, she asked twice, and two invokes went out.

    It is also what made the camera_invoke routing bug invisible: `camera_invoked` said True while
    the screen stayed black, and nothing in the system compared the two."""

    camera_events: list = field(default_factory=list)
    """Append-only trail of what actually HAPPENED to the camera: {t, kind}.

    The flags above are what Eura REASONS over, and they're the right primitive for that — simple,
    idempotent, no ordering to get wrong. But a boolean carries no time and no causality, so the
    system cannot ask the one question that has bitten us twice:

        "I invoked. Did a camera ever actually appear?"

    That's a TEMPORAL question. `camera_invoked=True` + a black screen is exactly what the routing
    bug looked like (#385), and nothing in the system compared the two because there was nothing to
    compare — no record that the invoke went out, and none that it failed to land.

    So the trail sits BESIDE the flags rather than replacing them. Kinds:
      invoked            — she emitted [LOOK]
      invoke_pushed      — the transport actually sent it to a live phone
      invoke_undelivered — she asked and no phone was listening (always a bug)
      invoke_skipped     — a camera was already open; we didn't pop a second
      opened / closed    — the phone reports what's on screen
      shown              — a photo arrived (the 0x03 frame reached the controller)
      declined           — they turned the look down, spoken or silent
      unavailable / available — permission

    Bounded: this is a session-lifetime list on an in-memory object, not an audit log."""

    # ============================================
    # METHODS
    # ============================================

    def update_frame(self, frame_data: bytes, provenance: str = "camera"):
        """Store the latest frame, with when it arrived and where it came from."""
        self.current_frame = frame_data
        self.frame_timestamp = datetime.now()
        self.frame_provenance = provenance
        # D4 — a new photo is a new question. The probe count arms the gate against a stylist who
        # keeps handing the work back over ONE piece of evidence; a fresh frame is her being
        # handed more, and carrying the count across it would force a verdict on a look she has
        # legitimately only just asked her first question about.
        self.consecutive_doubt_probes = 0
        # A2 (board CAMERA-AND-IMAGE-TESTING) — WHEN, on a monotonic clock. `frame_timestamp`
        # above is a wall-clock datetime for display; this is for arithmetic against the
        # turn clock, and a wall clock can step backwards under NTP mid-measurement.
        #
        # Written HERE rather than in hume.py because this is the ONE writer both prod and
        # the sim reach (camera_transport.receive_invocation_frame -> set_frame -> here).
        # The last time a camera fact lived only on the transport, the sim could not
        # exercise speculative scoring at all and nobody noticed because the sim looked
        # green.
        self.frame_arrived_at = time.monotonic()
        # HUMAN-1 — COUNTED HERE, for the reason the comment above gives about
        # `frame_arrived_at`: this is the ONE writer both prod and the sim reach. A counter
        # living on the transport is a counter the harness cannot exercise, and this round has
        # already booked one result off a gate the sim could not reach.
        self.camera_frames_seen += 1
        self.frame_seen_this_turn = True
        self.prewarm_completed_at = None
        # A visual summary belongs to exactly one photo. Clear it synchronously so the next
        # coaching turn cannot describe the previous image while this frame's slow ingest is
        # still running.
        self.latest_cv_context = None
        self.cv_context_timestamp = None
        # W1 — a NEW photo has not been looked at yet, so the previous frame's verdict on
        # readability must not survive it. Leaving a stale SUCCESSFUL_OBSERVATION here would
        # license claims about a photo nothing has read, which is the defect one frame later.
        self.look_state = None
        self.touch()  # Update activity timestamp

    def set_frame(self, frame_data: bytes, provenance: str = "camera"):
        """Alias for update_frame (for API consistency)"""
        self.update_frame(frame_data, provenance=provenance)

    def touch(self):
        """Update last activity timestamp (call on every user interaction)"""
        self.last_activity = datetime.now()

    def is_session_expired(self, timeout_minutes: int = 15) -> bool:
        """
        Check if session has been inactive too long.

        Args:
            timeout_minutes: Inactivity timeout (default: 15 minutes)

        Returns:
            True if session should be cleared

        Example:
            Last activity at 14:00
            Current time 14:16
            -> is_session_expired() returns True (16 min > 15 min)
        """
        if not self.last_activity:
            return True

        inactive_duration = datetime.now() - self.last_activity
        return inactive_duration > timedelta(minutes=timeout_minutes)

    def is_frame_stale(self) -> bool:
        """Is there no usable photo of what he is wearing? (Board #497 — R1.)

        THE 30-SECOND TIMER IS GONE, on BOTH doors. It was a live-viewfinder concept: a frame older
        than half a minute meant the camera had moved on. But a CAPTURED frame — tapped through the
        invocation sheet or attached in text — is that outfit until he shows a new one. Ageing it out
        produced two live defects: on text, where turn 1 now waits ~45s for the fork, every later
        rating turn was blind-coached ("send me a photo") of the outfit she had read one message
        earlier; and c1 defer-and-ask was structurally dead there, because the venue answer could
        never round-trip inside 30s.

        A frame is superseded by a NEW frame (update_frame overwrites, and receive_invocation_frame
        supersedes the verdict with it) or by session end (clear_temporary_state on the 15-minute
        inactivity check). Both are explicit signals; a clock was never one.

        WHAT THIS LEANS ON, stated so it is not discovered later: with the timer gone, "he changed
        clothes without telling her" is caught only by a new photo. That change-of-clothes signal is
        a known gap on the board, and killing the timer makes it more load-bearing, not less.
        """
        return self.current_frame is None

    def set_cv_context(self, cv_context: dict | None):
        """Store what the camera just saw on the body (+ stamp the time so coaching can age it out)."""
        self.latest_cv_context = cv_context
        self.cv_context_timestamp = datetime.now()

    def set_verdict(self, verdict: dict | None, frame_hash: str | None = None):
        """Store (or clear) the reasoner verdict artifact for the outfit in play (board #381).

        Mirrors set_cv_context, but the verdict is SESSION-LIVED — get_verdict does NOT age it. A
        new camera read supersedes it by calling this with the fresh verdict (or None if none was
        computed); session timeout clears it via clear_temporary_state. Pass None to invalidate.
        The harness seam (eura_mcp) and the later Visual-QA MMS reroute both write through here — one
        code path, so the harness exercises exactly what prod will.

        frame_hash identifies the PHOTO this verdict describes (board #484 Q1); pass it whenever the
        writer has one. Clearing (verdict=None) clears it too — a cleared verdict has no photo."""
        self.latest_verdict = verdict
        self.verdict_timestamp = datetime.now()
        self.latest_verdict_frame_hash = frame_hash if verdict is not None else None
        # A2 — when the prewarm finished, on the same monotonic clock as `frame_arrived_at`.
        # Only on a real verdict: clearing is not a completion, and stamping it on a clear
        # would report a prewarm that finished instantly.
        if verdict is not None:
            self.prewarm_completed_at = time.monotonic()

    def get_verdict(self) -> dict | None:
        """The verdict artifact to feed coaching THIS turn, or None. SESSION-LIVED: unlike
        get_fresh_cv_context there is no freshness window — it persists until a new camera read
        supersedes it or the session times out. A confident verdict on a stale perception is worse
        than no verdict, so invalidation is by explicit signal (new read / change-of-clothes at the
        reroute / timeout), never by a clock."""
        return self.latest_verdict

    def get_verdict_frame_hash(self) -> str | None:
        """The fingerprint of the photo get_verdict()'s artifact was computed for, or None."""
        return self.latest_verdict_frame_hash

    def set_frame_subject(self, frame_hash: str | None, subject: str | None):
        """Cache the cheap read for the photo identified by frame_hash.

        NO-OP WHEN frame_hash IS None, which is the whole reason this is a method and not two
        assignments. An unkeyed description cannot be matched back to a photo, and storing it under
        None makes `None == None` a cache HIT on the next photo — handing the new frame the previous
        frame's description, which is exactly the failure the hash exists to prevent."""
        if frame_hash is None:
            return
        self.frame_subject = subject
        self.frame_subject_hash = frame_hash

    def get_frame_subject(self, frame_hash: str | None) -> str | None:
        """The cheap read for THIS photo, or None.

        No freshness window, matching is_frame_stale: a captured frame is that outfit until a new
        frame supersedes it or the session ends. A None frame_hash is always a MISS (see
        set_frame_subject) — never a match against a stored None."""
        if frame_hash is None or self.frame_subject_hash != frame_hash:
            return None
        return self.frame_subject

    def prewarm_ordering(self, turn_started_at: float | None = None) -> dict | None:
        """A2 — the ordering answer for THIS frame, or None when there is nothing to say.

        THE QUESTION, verbatim from board #2 amendment 1: does the invocation frame arrive
        before or after the utterance the verdict answers, and what fraction of the prewarm
        is hidden behind the user speaking?

        `turn_started_at` is the monotonic stamp taken when the coaching turn opened, which
        is the best available proxy for END OF UTTERANCE — the CLM turn begins when Hume
        delivers a transcript, and Hume delivers a transcript when the user stops talking.
        It is a proxy and it is named as one: it includes Hume's own STT and end-of-turn
        silence window, so `prewarm_hidden_ms` is a slight OVER-estimate of what hides.
        Erring that way is deliberate — it biases against my own hypothesis rather than for
        it, so a result that still says "mostly blocking" is trustworthy.

        Returns monotonic-derived milliseconds only. No wall clock, no absolute times: the
        question is about intervals, and a wall clock can step under NTP mid-measurement.
        """
        if self.frame_arrived_at is None:
            return None
        out: dict = {"frame_arrived": True}
        if self.prewarm_completed_at is not None:
            out["prewarm_ms"] = round((self.prewarm_completed_at - self.frame_arrived_at) * 1000)
        if turn_started_at is None:
            return out
        gap_ms = round((turn_started_at - self.frame_arrived_at) * 1000)
        # NEGATIVE means the turn opened BEFORE the photo landed — he spoke, she asked to
        # look, and the frame arrived during her reply. That is the ordering CD predicted,
        # and it must be reported as a signed number rather than clamped: clamping would
        # make the two orderings indistinguishable, which is the whole question.
        out["frame_before_utterance_end_ms"] = gap_ms
        out["frame_arrived_first"] = gap_ms >= 0
        if self.prewarm_completed_at is not None:
            hidden = min(self.prewarm_completed_at, turn_started_at) - self.frame_arrived_at
            out["prewarm_hidden_ms"] = max(0, round(hidden * 1000))
            total = out.get("prewarm_ms") or 0
            out["prewarm_hidden_share"] = round(out["prewarm_hidden_ms"] / total, 3) if total else None
        return out

    # ---- camera trail ----
    _CAMERA_EVENTS_MAX = 60

    def note_quality(self, key: str, amount: int = 1) -> None:
        """Bump a per-session quality counter. NEVER RAISES.

        Called from failure paths (a canned turn, a reasoner failure) and from the turn's
        `finally` — the three places where an exception is least affordable. A telemetry
        bump must not be the reason a turn that already went wrong goes wronger.
        """
        try:
            self.quality_counters[key] = self.quality_counters.get(key, 0) + int(amount)
        except Exception:  # pragma: no cover — telemetry never gates a turn
            pass

    def record_camera_event(self, kind: str) -> None:
        """Append to the camera trail. Never raises — observability must not break the feature."""
        try:
            self.camera_events.append({"t": datetime.now().isoformat(), "kind": kind})
            if len(self.camera_events) > self._CAMERA_EVENTS_MAX:
                del self.camera_events[: -self._CAMERA_EVENTS_MAX]
        except Exception:  # pragma: no cover — a broken trail must never cost the user the camera
            pass

    def last_invoke_landed(self) -> bool | None:
        """Did the camera ACTUALLY appear the last time Eura asked for it?

        Returns None if she has never asked. Otherwise: did anything happen to the camera after her
        most recent `invoked`?

        This is the question a boolean cannot answer, and the one that would have caught the routing
        bug on the day it shipped: she invoked, the message went to a socketless session, the screen
        stayed black, and `camera_invoked=True` sat there looking perfectly healthy.

        NOTE this is deliberately weak-but-honest: "the user saw a camera OR told us why not". An
        `invoke_undelivered` (nobody listening) or a bare `invoked` with nothing after it means the
        ask went nowhere. A `declined`/`unavailable` counts as landed — she asked, and the system
        got a real answer back.

        NEVER RAISES. This runs on EVERY coaching turn (see process_user_request), so a malformed
        trail must cost us the diagnostic, not the user's turn. The writer was already guarded; the
        reader has to be too.
        """
        try:
            events = self.camera_events or []
            last_invoke = None
            for i in range(len(events) - 1, -1, -1):
                if events[i].get("kind") == "invoked":
                    last_invoke = i
                    break
            if last_invoke is None:
                return None
            after = {e.get("kind") for e in events[last_invoke + 1 :]}
            if "invoke_undelivered" in after:
                return False
            return bool(after & {"opened", "declined", "unavailable", "invoke_skipped", "shown"})
        except Exception:  # pragma: no cover — a broken trail must never cost the user a turn
            return None
        self.touch()

    def get_fresh_cv_context(self, max_age_seconds: int = CV_CONTEXT_MAX_AGE_SECONDS) -> dict | None:
        """The camera read to feed coaching THIS turn — but only while it's still fresh. Past the
        window we treat it as gone (returns None -> the prompt renders "nothing") so Eura doesn't
        keep styling against an outfit she saw much earlier in the session. A new invocation frame
        resets the clock; session timeout clears it entirely (clear_temporary_state)."""
        if not self.latest_cv_context or not self.cv_context_timestamp:
            return None
        age = (datetime.now() - self.cv_context_timestamp).total_seconds()
        return self.latest_cv_context if age <= max_age_seconds else None

    def add_to_history(self, user_input: str, mira_response: str, intents: list[str]):
        """Add exchange to conversation history (keep last 5)"""
        self.conversation_history.append(
            {"user": user_input, "mira": mira_response, "timestamp": datetime.now(), "intents": intents}
        )
        # THE ONLY MONOTONIC TURN COUNT ON THIS OBJECT. Incremented before the truncation below,
        # because everything that needs "how far into the session are we" was previously reading
        # `len(conversation_history)` — which saturates at 5 eleven lines down. Two live consumers
        # depended on that and both were wrong: `raw_session_logs.turn_number` stamped every turn
        # from the fifth onward as 5, so distillation's `ORDER BY turn_number` handed the LLM a
        # shuffled transcript (see turn_record.py:13-17), and the shop-context recency predicate
        # had nothing to measure distance with at all.
        self.turns_elapsed += 1

        # HUMAN-1 — the photo turn is OVER. Cleared here rather than at the top of the next
        # turn because in prod the frame arrives on its own WebSocket message BEFORE the CLM
        # turn opens, so a top-of-turn clear would wipe the flag the turn was about to read.
        self.frame_seen_this_turn = False

        # Keep only last 5 exchanges
        if len(self.conversation_history) > 5:
            self.conversation_history = self.conversation_history[-5:]

        # Update activity timestamp
        self.touch()

    def note_shop_turn(self, query: str | None, aesthetic: str | None = None) -> None:
        """Stamp the recency anchors for a successful shop narration.

        One writer for all four fields, so `last_shop_query` can never be set without the
        distance markers that decide whether it is still live.
        """
        if query:
            self.last_shop_query = query
        self.last_shop_turn = self.turns_elapsed
        self.last_shop_at = time.time()
        if aesthetic:
            self.last_shop_aesthetic = aesthetic

    def shop_context_fresh(self, *, max_turns: int = 4, max_seconds: float = 300.0) -> bool:
        """Is the last shop turn close enough to continue from?

        ONE PREDICATE, THREE CALLERS — the budget follow-through, the deictic referent and the
        carried aesthetic all read it, deliberately, because three separate clearing rules can
        disagree and produce a state where she continues a search she has forgotten the subject of.

        WHY A BOUND AT ALL. `last_shop_query` is documented as surviving the whole session ("NOT
        cleared fire-time — it must survive so the current turn can read it"), which is right for
        the turn after a search and wrong twelve turns later: a user who shops for hoodies, has a
        coaching conversation, and then says "less than 30" about something else entirely would get
        hoodies again. The failure mode this bound prevents is not "she loses the thread" — it is
        the opposite, "she cannot drop a subject", which reads worse.

        BOTH AXES, because they catch different shapes. A rapid ten-turn detour blows the turn
        budget while the clock is fine; a five-minute pause blows the clock while the turn count is
        fine. Either one alone lets the other through.
        """
        # THE FLAG LIVES HERE, at the one predicate all four behaviours read, rather than at four
        # call sites that could drift apart. Detector-and-logging still ship: every caller logs
        # what it WOULD have done before asking, so the rate is observable with the flag off.
        import utils.config as _cfg

        if not getattr(_cfg, "EURA_SHOP_CONTINUITY", False):
            return False
        if not self.last_shop_query:
            return False
        if self.last_shop_turn is None or self.last_shop_at is None:
            # Written by an older code path that predates the anchors. Fail CLOSED: a query with
            # no distance attached is a query we cannot date, and continuing from it is the exact
            # behaviour this predicate exists to bound.
            return False
        if (self.turns_elapsed - self.last_shop_turn) > max_turns:
            return False
        return (time.time() - self.last_shop_at) <= max_seconds

    def get_last_interaction(self) -> dict | None:
        """Get most recent exchange"""
        if self.conversation_history:
            return self.conversation_history[-1]
        return None

    def clear_temporary_state(self):
        """Clear frame and recent results (call after timeout)"""
        self.current_frame = None
        self.frame_timestamp = None
        self.frame_provenance = None
        # A2 — cleared with the frame they describe. A stamp that outlives its photo would
        # report the NEXT frame as having arrived before the session started.
        self.frame_arrived_at = None
        self.prewarm_completed_at = None
        # HUMAN-1 — cleared with the frame it describes. A timeout mid-turn would otherwise
        # leave the flag True, taking the body arm dark on the next turn with no photo in it.
        self.frame_seen_this_turn = False
        self.look_state = None
        self.latest_cv_context = None
        self.cv_context_timestamp = None
        self.frame_subject = None
        self.frame_subject_hash = None
        # Verdict is session-lived but session-scoped: a timeout ends the session, so the outfit it
        # described is no longer in play (board #381).
        self.latest_verdict = None
        self.verdict_timestamp = None
        self.latest_verdict_frame_hash = None
        self.last_rating = None
        self.last_suggested_outfit = None
        self.last_suggested_items = []
        self.reference_images = []
        # Also clear flow state
        self.current_flow = ConversationFlow.IDLE
        self.flow_start_time = None
        self.generation_history = []
        self.active_created_look = None
        self.created_look_history = []
        self.pending_create_outfit_request = None
        # Clear outcome tracking
        self.awaiting_outcome = False
        self.awaiting_outcome_turns = 0
        self.awaiting_outcome_outfit_id = None
        # Clear session-scoped shopping budget (board #4) so an expired session starts fresh
        self.shop_budget_max = None
        # Clear the empty-search flag (board commerce P2/P3) so a fresh session starts clean
        self.shop_search_empty = False
        # Same for the miss report and the brand-reachability verdict — a stale miss would make
        # her open a fresh turn apologising for a search that expired.
        self.shop_result_misses = {}
        self.shop_brand_unreachable = None
        self.shop_plan_interpretation = ""
        self.last_shop_queries = []
        # Reset the shop narration count (board commerce P4) to the curated default
        self.shop_product_count = 3
        # Clear any pending second-item offer (board Problem 5) so a fresh session starts clean
        self.shop_pending_item = None
        self.shop_pending_offered = False
        # Clear the awaiting-answer flag (board id 8 P5) so a new session can't read a stale
        # utterance as the answer to a question asked before it expired.
        self.shop_awaiting_item = False
        # A social cooldown is about the last few turns, not about the person — a new session
        # opens with commerce available again.
        self.social_cooldown_turns = 0
        # Clear the shown-products stash (board Problem 7) so a fresh session can't route a
        # purchase-intent utterance against stale picks or read them back.
        self.last_shop_products = []
        # Clear the prior shop query (board R3 P2) so an expired session can't resolve an
        # adjustment ("cheaper", "in olive") against a stale garment type.
        self.last_shop_query = None
        # The recency anchors and the carried aesthetic go with it — all four are one fact
        # ("what were we shopping for, and how long ago"), so they expire together or the
        # predicate reads a query that is gone.
        self.last_shop_turn = None
        self.last_shop_at = None
        self.last_shop_aesthetic = None
        self.shop_negative_terms = []
        self.shop_negative_attributes = []
        self.turns_elapsed = 0
        # Clear the seen-results signature so a fresh session redraws the strip it has never
        # shown. See `last_shop_result_sig`.
        self.last_shop_result_sig = None
        # Clear the card memory so a fresh session can't suppress a picture the user has never
        # seen. The window is short by design, and a session boundary is the shortest of all.
        self.recent_card_images = []

    def is_duplicate_request(self, user_input: str, window_seconds: int = 5) -> bool:
        """
        Check if this is a duplicate request within the time window.
        Prevents accidental double-taps or voice recognition duplicates.

        For requests like "Add this to my closet", we also check if the frame changed.

        Args:
            user_input: Current user request
            window_seconds: Time window to check for duplicates (default 5 seconds)

        Returns:
            True if this is likely a duplicate
        """
        import hashlib

        # Generate hash of current request
        current_hash = hashlib.md5(user_input.lower().strip().encode()).hexdigest()

        # For frame-dependent requests, include frame in hash
        if self.current_frame is not None and any(
            keyword in user_input.lower() for keyword in ["add", "rate", "analyze", "look"]
        ):
            # Include frame data hash to detect frame changes
            frame_hash = hashlib.md5(self.current_frame).hexdigest()
            current_hash = hashlib.md5((current_hash + frame_hash).encode()).hexdigest()

        # Check if same as last request
        if current_hash == self.last_request_hash:
            # Check if within time window
            last_interaction = self.get_last_interaction()
            if last_interaction:
                age = (datetime.now() - last_interaction["timestamp"]).total_seconds()
                if age < window_seconds:
                    return True

        # Update last request hash
        self.last_request_hash = current_hash
        return False

    def add_reference_image(
        self, image_data: bytes, image_type: str, confidence: float, usable_for: list[str], description: str
    ):
        """
        Add a reference image to session memory.
        Automatically removes oldest if at MAX_REFERENCES limit.

        Args:
            image_data: Raw image bytes
            image_type: Classification type ('outfit', 'item', 'inspiration', 'location', 'unknown')
            confidence: Classification confidence (0.0-1.0)
            usable_for: List of valid use cases
            description: Brief description of image content
        """
        # Remove oldest if at limit
        if len(self.reference_images) >= self.MAX_REFERENCES:
            removed = self.reference_images.pop(0)
            logger.info(f"Removed oldest reference image ({removed['type']}) - at MAX_REFERENCES limit")

        # Add new reference
        self.reference_images.append(
            {
                "data": image_data,
                "type": image_type,
                "confidence": confidence,
                "usable_for": usable_for,
                "description": description,
                "uploaded_at": datetime.now(),
            }
        )

        logger.info(f"Added reference image (type={image_type}, confidence={confidence:.2f})")
        self.touch()

    def has_references(self) -> bool:
        """Check if any reference images are stored"""
        return len(self.reference_images) > 0

    def get_references_by_type(self, image_type: str) -> list[dict]:
        """Get all reference images of a specific type"""
        return [ref for ref in self.reference_images if ref["type"] == image_type]

    def get_usable_references(self, use_case: str) -> list[dict]:
        """
        Get reference images that can be used for a specific purpose.

        Args:
            use_case: One of 'outfit_comparison', 'color_extraction', 'vibe_matching', 'trip_planning'

        Returns:
            List of reference image dicts that support this use case
        """
        return [ref for ref in self.reference_images if use_case in ref.get("usable_for", [])]

    def clear_references(self):
        """Clear all reference images"""
        count = len(self.reference_images)
        self.reference_images = []
        logger.info(f"Cleared {count} reference images")

    # ============================================
    # FLOW MANAGEMENT METHODS
    # ============================================

    def set_flow(self, flow: ConversationFlow, clear_history: bool = True):
        """
        Transition to a new conversation flow.

        Args:
            flow: The new flow to enter
            clear_history: Whether to clear generation_history (default True for new flows)

        Example:
            state.set_flow(ConversationFlow.GENERATION)
            # Later, after generating outfit...
            state.add_to_generation_history(outfit, params)
        """
        previous_flow = self.current_flow
        self.current_flow = flow
        self.flow_start_time = datetime.now()

        # Clear generation history when leaving GENERATION flow
        if clear_history and previous_flow == ConversationFlow.GENERATION and flow != ConversationFlow.GENERATION:
            self.generation_history = []
            self.last_suggested_outfit = None  # Clear synced outfit too
            self.locked_items = []
            self.item_swap_history = []
            self.redo_stack = []

        logger.info(f"Flow transition: {previous_flow.value} -> {flow.value}")
        self.touch()

    def clear_flow(self):
        """Return to IDLE state, clearing flow-specific data."""
        self.set_flow(ConversationFlow.IDLE, clear_history=True)

    def is_flow_expired(self, timeout_minutes: int = 5) -> bool:
        """
        Check if current flow has timed out due to inactivity.

        Args:
            timeout_minutes: Minutes of inactivity before flow expires

        Returns:
            True if flow should be reset to IDLE
        """
        if self.current_flow == ConversationFlow.IDLE:
            return False

        # Use last_activity (updated on every request) not flow_start_time
        if not self.last_activity:
            return True

        elapsed = datetime.now() - self.last_activity
        return elapsed > timedelta(minutes=timeout_minutes)

    def add_to_generation_history(self, outfit: dict, params: dict):
        """
        Add an outfit suggestion to generation history.

        Args:
            outfit: The generated outfit result
            params: Parameters used (occasion, formality, weather, etc.)
        """
        # Enforce max history size
        if len(self.generation_history) >= self.MAX_GENERATION_HISTORY:
            self.generation_history.pop(0)

        self.generation_history.append(
            {"outfit": outfit, "params": params, "timestamp": datetime.now(), "rejected": False, "rejected_items": []}
        )

        # Keep last_suggested_outfit in sync for reject_item handler
        self.last_suggested_outfit = outfit

        logger.debug(f"Added outfit to generation history (total: {len(self.generation_history)})")

    def reject_current_outfit(self, rejected_item_ids: list[str] = None):
        """
        Mark the most recent outfit suggestion as rejected.
        Optionally specify which specific items were rejected.

        Args:
            rejected_item_ids: List of specific item IDs that were rejected.
                              If None, marks entire outfit as rejected.
        """
        if not self.generation_history:
            return

        self.generation_history[-1]["rejected"] = True
        if rejected_item_ids:
            self.generation_history[-1]["rejected_items"].extend(rejected_item_ids)

        logger.info(f"Rejected outfit (items: {rejected_item_ids or 'all'})")

    def get_rejected_item_ids(self) -> list[str]:
        """
        Get all item IDs that have been rejected in current generation flow.
        Used to exclude these items from next generation.

        Returns:
            List of item IDs to exclude from generation
        """
        rejected = []
        for entry in self.generation_history:
            if entry["rejected"]:
                # Add specific rejected items
                rejected.extend(entry["rejected_items"])
                # Also add all items from fully rejected outfits
                if not entry["rejected_items"]:
                    outfit_items = entry.get("outfit", {}).get("items", [])
                    rejected.extend([item.get("item_id") for item in outfit_items if item.get("item_id")])

        return list(set(rejected))  # Deduplicate

    def get_last_generation_params(self) -> dict | None:
        """
        Get parameters from the most recent generation.
        Used to adjust params for refinement requests like more casual.

        Returns:
            Dict of params or None if no generation history
        """
        if not self.generation_history:
            return None
        return self.generation_history[-1].get("params", {})

    def get_generation_by_index(self, index: int) -> dict | None:
        """
        Get a specific outfit from generation history by index.
        Used for go back to the first or second one requests.

        Args:
            index: 0-based index (0 = first suggestion)

        Returns:
            Outfit dict or None if index out of range
        """
        if 0 <= index < len(self.generation_history):
            return self.generation_history[index].get("outfit")
        return None

    def lock_items(self, item_ids: list[str]):
        """Lock specific items so they're kept during regeneration."""
        self.locked_items = list(set(self.locked_items + item_ids))
        logger.info(f"Locked items: {self.locked_items}")

    def unlock_all_items(self):
        """Clear all item locks."""
        self.locked_items = []

    def record_item_swap(
        self,
        category: str,
        old_item_id: str,
        new_item_id: str,
        old_item_name: str = "",
        new_item_name: str = "",
        is_undo: bool = False,
    ):
        """Record an individual item swap for undo capability.

        When is_undo=True the swap is pushed onto the redo stack instead of
        clearing it, so the user can say "redo" to reverse the undo.
        """
        from datetime import datetime

        swap = {
            "category": category,
            "old_item_id": old_item_id,
            "new_item_id": new_item_id,
            "old_item_name": old_item_name,
            "new_item_name": new_item_name,
            "timestamp": datetime.now(),
        }
        if len(self.item_swap_history) >= self.MAX_SWAP_HISTORY:
            self.item_swap_history.pop(0)
        self.item_swap_history.append(swap)

        if is_undo:
            # Push the *reverse* onto redo so redo re-applies the original swap
            self.redo_stack.append(
                {
                    "category": category,
                    "old_item_id": new_item_id,  # after undo, "old" is the restored item
                    "new_item_id": old_item_id,  # "new" is the item we undid away from
                    "old_item_name": new_item_name,
                    "new_item_name": old_item_name,
                    "timestamp": datetime.now(),
                }
            )
        else:
            # Any new manual swap invalidates the redo stack
            self.redo_stack.clear()

        logger.debug(f"Recorded swap: {old_item_name or old_item_id} -> {new_item_name or new_item_id}")

    def get_last_swap_for_category(self, category: str) -> dict | None:
        """Get the most recent swap for a category (for undo)."""
        for swap in reversed(self.item_swap_history):
            if swap["category"] == category:
                return swap
        return None

    def pop_redo(self) -> dict | None:
        """Pop the most recent undone swap for redo. Returns None if empty."""
        return self.redo_stack.pop() if self.redo_stack else None

    def has_active_generation(self) -> bool:
        """
        Check if we have an active outfit that can be refined/rejected.

        Returns True if:
        - In GENERATION flow with history, OR
        - Have a last_suggested_outfit (from any recent generation)
        """
        if self.current_flow == ConversationFlow.GENERATION and len(self.generation_history) > 0:
            return True
        # Also return True if we have a last_suggested_outfit (handles cross-flow refinement)
        return self.last_suggested_outfit is not None

    def should_surface_observation(self, observation_key: str) -> bool:
        """Check if a taste observation should be surfaced (max 1 per session)."""
        return len(self.surfaced_observations) < 1

    def mark_observation_surfaced(self, observation_key: str):
        """Record that a taste observation was shown to the user."""
        self.surfaced_observations.add(observation_key)

    def __repr__(self) -> str:
        """String representation for debugging"""
        return (
            f"SessionState(user={self.user_id[:8]}..., "
            f"session={self.session_id[:8]}..., "
            f"flow={self.current_flow.value}, "
            f"has_frame={self.current_frame is not None}, "
            f"history_len={len(self.conversation_history)}, "
            f"gen_history={len(self.generation_history)}, "
            f"references={len(self.reference_images)})"
        )
