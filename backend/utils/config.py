"""
Configuration for Mira backend.
Loads settings from environment variables.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Load environment variables from .env file
env_path = Path(__file__).parent.parent / ".env"
load_dotenv(env_path)

# =============================================================================
# Database Configuration
# =============================================================================
# Support Railway's DATABASE_URL or individual DB_ vars (local dev)
_database_url = os.getenv("DATABASE_URL", "")

if _database_url:
    # Parse DATABASE_URL (postgresql://user:password@host:port/database)
    from urllib.parse import urlparse

    _parsed = urlparse(_database_url)
    DATABASE_CONFIG = {
        "host": _parsed.hostname or "localhost",
        "port": str(_parsed.port or 5432),
        "database": (_parsed.path or "/railway").lstrip("/"),
        "user": _parsed.username or "postgres",
        "password": _parsed.password or "",
    }
    DATABASE_URL = _database_url
else:
    DATABASE_CONFIG = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": os.getenv("DB_PORT", "5432"),
        "database": os.getenv("DB_NAME", "mira_db"),
        "user": os.getenv("DB_USER", "postgres"),
        "password": os.getenv("DB_PASSWORD", ""),
    }
    DATABASE_URL = (
        f"postgresql://{DATABASE_CONFIG['user']}:{DATABASE_CONFIG['password']}"
        f"@{DATABASE_CONFIG['host']}:{DATABASE_CONFIG['port']}/{DATABASE_CONFIG['database']}"
    )

# =============================================================================
# Pinterest OAuth Configuration
# =============================================================================
# Get these from: https://developers.pinterest.com/apps/
PINTEREST_CONFIG = {
    "app_id": os.getenv("PINTEREST_APP_ID", ""),
    "app_secret": os.getenv("PINTEREST_APP_SECRET", ""),
    "redirect_uri": os.getenv("PINTEREST_REDIRECT_URI", ""),
    # OAuth scopes required for style DNA extraction
    "scopes": ["boards:read", "pins:read", "user_accounts:read"],
}

# Pinterest Access Token (for development/testing without full OAuth flow)
# Generate at: https://developers.pinterest.com/apps/ -> Generate Access Token
PINTEREST_ACCESS_TOKEN = os.getenv("PINTEREST_ACCESS_TOKEN", os.getenv("PINTEREST_SANDBOX_TOKEN", ""))


# Validate Pinterest config is set (will be needed before using Pinterest features)
def is_pinterest_configured() -> bool:
    """Check if Pinterest OAuth credentials are configured"""
    return bool(PINTEREST_CONFIG["app_id"] and PINTEREST_CONFIG["app_secret"] and PINTEREST_CONFIG["redirect_uri"])


def has_pinterest_access_token() -> bool:
    """Check if a Pinterest access token is available for testing"""
    return bool(PINTEREST_ACCESS_TOKEN)


# =============================================================================
# Style DNA Configuration
# =============================================================================
STYLE_DNA_CONFIG = {
    # Maximum pins to process per Pinterest board
    "max_pins_per_board": int(os.getenv("STYLE_DNA_MAX_PINS_PER_BOARD", "100")),
    # Maximum boards to process per user
    "max_boards": int(os.getenv("STYLE_DNA_MAX_BOARDS", "20")),
    # Minimum confidence for fashion board detection
    "min_board_confidence": float(os.getenv("STYLE_DNA_MIN_BOARD_CONFIDENCE", "0.3")),
    # Batch size for FashionCLIP processing
    "embedding_batch_size": int(os.getenv("STYLE_DNA_BATCH_SIZE", "10")),
}

# =============================================================================
# Computer Vision Configuration (FASHN Migration)
# =============================================================================


def get_cv_config():
    """
    Load CV config from environment variables.

    NOT cached - reads from environment every call for runtime flexibility.
    For LaunchDarkly integration, replace environment reads with LD client calls.

    Returns:
        dict: CV configuration with segmentation model settings and validation thresholds
    """
    return {
        # Model Selection
        "segmentation_model": os.getenv("CV_SEGMENTATION_MODEL", "fashn"),  # Switched to FASHN
        "enable_fallback": os.getenv("CV_ENABLE_FALLBACK", "true").lower() == "true",
        # Classes to Extract
        "extract_classes": [3, 4, 5, 6],  # FASHN: TOP, DRESS, SKIRT, PANTS (or B2 equivalents)
        # Validation Thresholds (relative to person region if available)
        "min_mask_area_ratio_person": float(os.getenv("CV_MIN_AREA_RATIO_PERSON", "0.05")),  # 5% of person bbox
        "max_mask_area_ratio_person": float(os.getenv("CV_MAX_AREA_RATIO_PERSON", "0.70")),  # 70% of person bbox
        # Validation Thresholds (fallback to frame if no person bbox)
        "min_mask_area_ratio_frame": float(os.getenv("CV_MIN_AREA_RATIO_FRAME", "0.01")),  # 1% of frame
        "max_mask_area_ratio_frame": float(os.getenv("CV_MAX_AREA_RATIO_FRAME", "0.50")),  # 50% of frame
        # Mask Quality Thresholds
        "max_connected_components": int(os.getenv("CV_MAX_COMPONENTS", "5")),
        "max_hole_fill_ratio": float(os.getenv("CV_MAX_HOLE_FILL", "0.30")),
        "min_absolute_pixels": int(os.getenv("CV_MIN_PIXELS", "500")),
        # Aspect Ratio Bounds
        "min_aspect_ratio": float(os.getenv("CV_MIN_ASPECT", "0.2")),
        "max_aspect_ratio": float(os.getenv("CV_MAX_ASPECT", "5.0")),
    }


# Initialize CV config (call get_cv_config() to get fresh values)
CV_CONFIG = get_cv_config()

# =============================================================================
# Non-Worn Segmentation Configuration (Background Removal)
# =============================================================================
# When set, non-worn items (handheld, laid_flat, hanger) use rembg background
# removal instead of FASHN human parsing. FASHN fails on non-worn items because
# it needs a body to parse against.
# Valid values: None (FASHN only), "u2net", "isnet-general-use"
CV_NONWORN_MODEL = os.getenv("CV_NONWORN_MODEL", None)

# =============================================================================
# Research Stack Configuration (N4)
# =============================================================================
TOMORROW_IO_API_KEY = os.getenv("TOMORROW_IO_API_KEY", "")
# GEMINI_API_KEY already loaded by visualization service — research reuses it

# =============================================================================
# Hume Octave TTS Configuration (bridge voice + pre-rendered audio)
# =============================================================================
# Server-side only. This key is NO LONGER shared with the frontend — EXPO_PUBLIC_*
# values ship inside the bundle, so the phone now gets a short-lived minted token
# (services/hume/access_token.py) and this stays in Railway. Used by EVI
# WebSocket). Required for runtime bridge TTS and one-time audio pre-rendering.
HUME_API_KEY = os.getenv("HUME_API_KEY", "")

# =============================================================================
# Tavily Live-Search Enrichment (web_enrichment.py)
# =============================================================================
# Optional. When TAVILY_API_KEY is unset OR EURA_WEB_ENRICHMENT_ENABLED is not
# truthy, enrichment never fires and the coaching pipeline behaves exactly as
# before. Enrichment is additive and fallback-safe — never a hard dependency.
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
EURA_WEB_ENRICHMENT_ENABLED = os.getenv("EURA_WEB_ENRICHMENT_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# =============================================================================
# Venue dress-code research (chat_handlers._handle_venue_dress_code)
# =============================================================================
# EURA_VENUE_RESEARCH_ENABLED gates the venue_dress_code Gemini grounded-search
# call (get_venue_dress_code, ~3.9s). DEFAULT OFF for TestFlight. Why off:
#   - Famous venues (Carbone): Haiku answers well from training — research redundant.
#   - Obscure-real (Hestia): research helps only when it grounds (nondeterministic).
#   - Unknown/fake (Qhvarn/Velloria): research confabulates a confident dress code
#     ~2/3 of the time with no machine-detectable signal — uncloseable without a
#     corroboration build (#203).
#   - Dominant latency stage, and the latency can't be gated off the result
#     (grounded vs ungrounded is only known AFTER the 3.9s call) — only NOT firing
#     the call removes it.
# When OFF: venue turns fall through to Haiku's coaching path (knows famous venues,
#   hedges/answers-generically on unknowns), no research block injected.
# When ON: restores the safe-gated path — #204 trust gate (discard ungrounded) +
#   afea64b unknown-signal hedge — NOT the raw confabulation.
# Re-enable gated on TestFlight usage data: if venue dress-code asks are rare or
#   famous-skewed → keep off / delete; if common AND obscure-skewed → build a
#   PRE-CALL gate (fire only when Haiku doesn't recognize the venue) so the 3.9s is
#   paid only on the tail that actually needs it.
# Refs: #201 (venue confab), #202 (celebrity-path twin), #203 (hedge-on-unknown),
#   #204 + afea64b (safety gates that stay intact behind this flag).
EURA_VENUE_RESEARCH_ENABLED = os.getenv("EURA_VENUE_RESEARCH_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# =============================================================================
# Conversational shop (chat_handlers._handle_shop_for_item)
# =============================================================================
# EURA_SHOP_ENABLED gates the shop_for_item live product search (SerpAPI via the
# brand_gate_filtered engine) + Eura's product narration. DEFAULT OFF: the handler
# is on main but stays dark in prod until validated. NOTE the prod path is NOT a
# silent no-op — the live CLM ignores the product CARDS (result['data']) but Eura's
# narration is in result['response'], which IS spoken. So with this OFF, Eura
# deflects instead of running a search or verbally recommending products; with it
# ON she does the full shop. Call-time read so the build-loop MCP can monkeypatch it
# per run (eura_mcp send_message `shop` override, cleared on reset).
# ALWAYS ON (Marcus, board #126). "There is no scenario where shopping is off." The default
# flipped from OFF to ON and the deflection arm it gated is deleted -- there is no longer any
# product behaviour behind this. If Shopify degrades that is a runtime error handled at the API
# layer, not a feature flag.
#
# THE NAME SURVIVES AS A TEST AND HARNESS AFFORDANCE ONLY. `--shop off` and ~9 test modules
# monkeypatch it to exercise the search path's absence, and that is worth keeping: it is how a
# commerce A/B is run. It is no longer a product state, and nothing user-facing reads it to
# decide whether to apologise.
EURA_SHOP_ENABLED = os.getenv("EURA_SHOP_ENABLED", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Does an UNKNOWN-gender product row reach a men-first query?
#
# `normalize._extract_gender` now writes 'unknown' rather than guessing 'men' for a store that
# marks gender on most of its catalogue and sells womenswear (see brand_config for the
# measurement). That write is strictly more accurate whatever we do here — so the rollback seam
# is the READ, not the write. Off (the default) is the permissive reading and reproduces the
# behaviour every query had before: unknown rows are still shown to a men-first profile. On is
# the strict reading that actually collects the win.
#
# THE FLAG EXISTS BECAUSE THE WRITE SIDE CANNOT BE REVERTED CHEAPLY. `gender` is overwritten by
# the 07:00 UTC sync's UPSERT, so undoing a bad ingest rule means merging a revert AND waiting
# for (or forcing) another full resync, with wrong strips shipping in between. Flipping an env
# var is seconds. Measured cost of turning it ON: the men/unisex pool goes 12,416 -> 10,842
# (-12.7%) and the 605 women's rows currently leaking into it go to 0.
EURA_GENDER_STRICT = os.getenv("EURA_GENDER_STRICT", "off").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Voice-path SerpAPI budget for the conversational shop (NOT the global SERPAPI_*
# defaults, which stay at 15s/2 for the off-voice Mart REST feed + fixture recorder).
# Read by services/mart/recommend.py and threaded into a voice-scoped SearchService.
# Board #27: the original 5s/1 cap was too tight for SerpAPI google_shopping latency,
# which is highly variable (measured sub-100ms when SerpAPI has the query cached, up to
# >10s on a cold query). Cold queries blew the 5s budget on both attempts and the search
# returned [] silently -> no products on the shop turn. Raised to 12s/2. This no longer
# needs to fit the 2-5s spoken-response budget because EURA_SHOP_ASYNC (default ON) runs
# the search as a BACKGROUND task after the canned bridge is already spoken; the 25s
# EURA_SHOP_SEARCH_TIMEOUT outer ceiling still bounds the fire-and-forget task.
#
# 2026-08-31 — THE ARITHMETIC NOW HAS TO CLOSE, because until this commit these two never reached
# the request at all on the hybrid engine prod runs (factory.get_retriever forwarded them only on
# the serpapi branch), so the voice path used SearchService's 15s/2 env defaults. Forwarding them
# at 12s/2 would have been a half-fix: 3 attempts x 12s + 1.8s backoff is 37.8s, still past the
# 25s EURA_SHOP_SEARCH_TIMEOUT ceiling that CANCELS the task and loses the turn's results
# entirely. And 12s barely clears the >10s cold tail measured above, so ANY retry guarantees a
# blown ceiling.
#
# So: ONE retry, and a timeout that leaves room for it. 2 attempts x 11s + 0.6s backoff = 22.6s,
# under 25s with margin. A retry only ever fires on a transport exception (search_service returns
# an EMPTY result without retrying), which is the case worth one more try; a cold query that needs
# more than 11s was going to miss the peek window regardless, and the background delivery now
# carries it.
#
# 2026-09-14 — ONE LONG WAIT, NO RETRY. "find me zara pants" timed out: brand-named Google Shopping
# queries now measure 9-24s cold (mens zara pants 15.6s, zara pants 16.8s, mens uniqlo shirts
# 22.8s; unbranded mens navy chinos 4.1s). At 11s both attempts died on every one of them, and a
# retry after a READ timeout resends the identical query and restarts the clock — the 22.6s went
# on two waits that could each only fail. 18s in a single attempt clears most of that tail, and
# still lands before the text path's 22.5s plain-reveal mark and under the 25s cancel ceiling.
# Connection failures fail in ~3s now (search_service splits connect from read), so dropping
# the retry costs little. The fallback for a fast "no results" answer spends only what is left
# of the same 18s (search_service), so it does not add to the worst case.
#
# The invariant is asserted in tests/test_shop_delivery.py — change either number and the test
# recomputes it against EURA_SHOP_SEARCH_TIMEOUT rather than trusting the comment.
EURA_SHOP_SERPAPI_TIMEOUT = float(os.getenv("EURA_SHOP_SERPAPI_TIMEOUT", "18"))
EURA_SHOP_SERPAPI_MAX_RETRIES = int(os.getenv("EURA_SHOP_SERPAPI_MAX_RETRIES", "0"))
# The Shopify Catalog leg runs BEFORE the SerpAPI fallback on the hybrid engine and its client
# default is 30s — longer than the whole 25s shop ceiling. It normally answers in ~0.4s, so on the
# voice/text shop path it gets a short leash and a slow Catalog falls through to SerpAPI in time.
EURA_SHOP_CATALOG_TIMEOUT = float(os.getenv("EURA_SHOP_CATALOG_TIMEOUT", "3"))
# SOFT DEADLINE ON THE OPEN-WEB LEG, chat path only. When Shopify Catalog has ALREADY returned rows
# and the retriever widens to SerpAPI (a brand with no first-party storefront, a thin gated pool),
# wait this long for SerpAPI and then ship the catalog rows. Brand-named Google Shopping queries
# measure 9-24s cold, so even the single 18s attempt above leaves a person waiting most of the text
# door's budget with reseller rows already in hand (commerce probe 2026-09-15: 12-15 of 108 turns
# ended "Couldn't pull anything clean"). The SerpAPI call is not cancelled — it finishes on its own
# thread and its result is dropped.
EURA_SHOP_OPENWEB_SOFT_DEADLINE_S = float(os.getenv("EURA_SHOP_OPENWEB_SOFT_DEADLINE_S", "7"))

# BACKGROUND builds (the Mart feed: first drop, daily cron, harness) — nobody is waiting on a single
# search, so the budget is set for SerpAPI's behaviour, not a voice turn. 2026-09-15, during SerpAPI's
# Google-side incident: cold searches took 20-60s, and the feed's inherited 15s x 3 attempts gave up
# on searches SerpAPI then finished and cached. One 60s wait keeps what arrives; a retry after a read
# timeout only resends the same search and restarts the clock.
EURA_MART_SERPAPI_TIMEOUT = float(os.getenv("EURA_MART_SERPAPI_TIMEOUT", "60"))
EURA_MART_SERPAPI_MAX_RETRIES = int(os.getenv("EURA_MART_SERPAPI_MAX_RETRIES", "0"))
# A need that came back EMPTY in a background build is re-run once at the end of the build, after
# this pause, instead of costing its slot. 0 disables. SerpAPI returns intermittent false "no results"
# (HTTP 200, status Success) and caches them for an hour; search_service forces a fresh search when it
# repeats a query that last answered with one.
EURA_MART_EMPTY_NEED_RETRY_DELAY_S = float(os.getenv("EURA_MART_EMPTY_NEED_RETRY_DELAY_S", "15"))

# EURA_SHOP_REQUERY_ENABLED gates the engine's open-web requery fallback (empty-gate +
# brand-match-floor) on the VOICE path. DEFAULT ON (board commerce P2/P6): the requery
# now fires only on a THIN gated result (recommend.py passes requery_below=3), and the
# shop path is async by default (EURA_SHOP_ASYNC, 25s background ceiling) so the 2nd
# SerpAPI call never blocks the spoken turn. Set to 0/false to revert to v1 (no requery).
# This is the on/off gate; recommend.py's requery_below=3 is the thin-result threshold.
EURA_SHOP_REQUERY_ENABLED = os.getenv("EURA_SHOP_REQUERY_ENABLED", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_SHOP_ASYNC decouples shop_for_item from the voice turn (board #20): Phase 1
# returns a fast canned "give me a sec" bridge and fires the SerpAPI search as a
# background task; Phase 2 narrates the products on a later, narration-compatible turn.
# DEFAULT ON. OFF = the synchronous handler (the voice turn blocks on SerpAPI) — instant
# rollback. Call-time read so the build-loop MCP can monkeypatch it per run.
EURA_SHOP_ASYNC = os.getenv("EURA_SHOP_ASYNC", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_SHOP_INFLIGHT_AWAIT_SEC (board R3 P0 — same-turn delivery): the bounded window a
# shop turn waits INLINE for the backgrounded SerpAPI search before falling back to the
# canned bridge. A warm SerpAPI query returns sub-100ms, so most first-shop turns narrate
# products in the SAME turn (fixing the ~80-90% bridge rate — and the prod CLM gap, since
# the narration lands in result["response"], which api/routes/hume.py already speaks).
# A cold query (>8s) still bridges and narrates on the next turn via _narrate_pending_shop
# — the peek is non-consuming, so the background result survives. 0 disables the peek =>
# exact current async bridge behavior (instant rollback). Call-time read (monkeypatchable).
# EURA_SHOP_PUSH_ON_COMPLETE: deliver a finished background shop search to the phone immediately,
# instead of when the user next happens to speak.
#
# Prod 2026-08-31: the search for "h and m shirts" finished at 10.6s and the cards reached the
# screen 33 SECONDS LATER, when the user gave up waiting and said "Hello." `_fire_shop_search`'s
# done-callback stashed the products on `_pending_shop` and notified nobody, and
# `_narrate_pending_shop` has exactly one production caller — inside `process_user_request`.
#
# Cards only; there is no backend path to make Hume speak outside a CLM turn. She still narrates on
# the next turn (as a back-reference once the cards are already up).
#
# DEFAULT ON. It also gates the `shop_pending` frame, so turning it off silences the spoken
# progress beat too — which is deliberate: only this path sends the `shop_done` that ends the beat,
# and a beat with no terminator latches for the rest of the session. Set to 0/false for an instant
# revert to "the cards wait for the user to speak again".
EURA_SHOP_PUSH_ON_COMPLETE = os.getenv("EURA_SHOP_PUSH_ON_COMPLETE", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# 2026-08-31 — THE DEFAULT IS DERIVED FROM THE FLAG ABOVE, and that is the whole point.
#
# The 8s window existed because the peek was the ONLY way a cold query ever got narrated: miss it
# and the products sat in memory until the user happened to speak again (measured at 33 seconds of
# blank screen). Cutting it to 2s is correct ONLY once EURA_SHOP_PUSH_ON_COMPLETE is delivering
# those cards independently.
#
# Cut it while the push is off and you make the reported bug MORE frequent, not less: every query
# in the 2-8s band stops narrating inline and starts bridging, and with nothing to deliver it, each
# one waits for the user's next utterance. That is the 33-second freeze, on more turns. Pinning the
# two together here means the pair cannot be half-enabled by a rollback of one flag — which is
# exactly what a rollback of one flag is for.
#
# With the push ON, 2s is right for three reasons: the peek only has to catch WARM queries (the
# note above measures them sub-100ms); an 8s hold was itself part of what the freeze felt like,
# since she said nothing for eight seconds on a turn whose whole purpose was "one sec"; and
# `user_message` holds the phone in `thinking` for as long as the CLM turn is open, so an 8s hold
# gated out the 6s progress beat every single time, silently, with no ack to say why.
#
# An explicit env var still wins over both.
EURA_SHOP_INFLIGHT_AWAIT_SEC = float(
    os.getenv("EURA_SHOP_INFLIGHT_AWAIT_SEC", "2.0" if EURA_SHOP_PUSH_ON_COMPLETE else "8.0")
)

# EURA_SHOP_TASTE_REORDER (board P7): apply the mart feed's taste reorder to the
# conversational shop path too. Without it, taste only ranks which brands enter the
# search; an off-taste in-budget product from an on-graph brand (e.g. a dressy Bonobos
# trouser for a streetwear "pants" ask) can still lead. ON => recommend.py runs
# _apply_taste_sourcing with toward=[taste_identity] post-fetch, so on-taste graph brands
# sort above off-taste ones (soft demotion, never a drop). Its OWN flag, independent of the
# feed's graph_prefer, so the frozen gate-vs-raw A/B stays untouched. DEFAULT ON; set to
# 0/false for an instant revert to the plain graph-first partition.
EURA_SHOP_TASTE_REORDER = os.getenv("EURA_SHOP_TASTE_REORDER", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_SHOP_SOURCE_QUALITY (CD #233 item 1): apply the mart source-quality stage to the
# conversational shop path — floor-backed DROP of pure-P2P resale (Poshmark/eBay/Grailed)
# + retailer-rank demote of factory/outlet + mixed marketplaces. INDEPENDENT of the taste-
# reorder flag on purpose (build req 2): source quality is a legitimacy/attribution concern,
# not a taste one, so it must hold even with taste-reorder off. Runs post-fetch before the
# taste reorder / graph partition. DEFAULT ON; 0/false reverts to today's behavior.
EURA_SHOP_SOURCE_QUALITY = os.getenv("EURA_SHOP_SOURCE_QUALITY", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


# EURA_C3_SILHOUETTE_FILTER (C3, board #171/#172): drop products whose own TITLE argues
# against the silhouette he asked for. `find_me_pieces` reproduced 3 of 3 in the Phase I wave
# with "slim profile, leather sole, NOTHING CHUNKY ABOUT IT" on a boot, and two of the three
# runs failed the output gate on `contradicted_rationale` for exactly that sentence.
#
# `contradicts_silhouette` and `excluded_silhouettes` were built and tested in the round and
# NOTHING CALLED THEM. Default OFF, like every other Phase I flag.
#
# THIS IS THE EXCLUSION DIRECTION AND IT DOES NOT CONTRADICT `constraint_modifiers`, which
# deliberately keeps silhouette words OUT of the must-match set because requiring them drops
# real recommendations (no product title contains the word "chunky"). Requiring `slim` in a
# title and dropping a title that says `chunky` are different asks; `test_c3_silhouette.py`
# holds the asymmetry.
EURA_C3_SILHOUETTE_FILTER = os.getenv("EURA_C3_SILHOUETTE_FILTER", "off").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_SHOP_AGE_FILTER (Problem 8 R2, FIX 1): hard-drop kids/children's items from the
# conversational shop results by a whole-word title match on the PLURAL/possessive kids forms
# (kids/childrens/toddler/infant/youth/boys/girls). GENDER cross-filtering is handled upstream by the
# engine's _apply_gender_filter (resolved query gender, word-bounded, floor); this only fills
# the AGE gap the engine doesn't cover. Never-empty guard: if the drop would leave < 2
# products it's skipped and logged (a thin drop signals noise, not a reason to starve
# narration). Runs post-fetch after the budget cap, before the source-quality stage. DEFAULT
# ON; 0/false reverts to today's behavior.
EURA_SHOP_AGE_FILTER = os.getenv("EURA_SHOP_AGE_FILTER", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_SHOP_CONSTRAINT_ENFORCEMENT: apply what the user SAID as an acceptance test on the
# conversational shop result — colour, material/weight, and the garment subtype the category fold
# dropped. The rule is "drop only when we have something better; always report": a constraint that
# at least one product satisfies DROPS the ones that don't, and a constraint nothing satisfies
# keeps everything and records a miss for the narrator. Subtype never drops, only reorders.
#
# DEFAULT OFF, same "merges to main but stays dark until validated" pattern as EURA_SHOP_ENABLED.
# OFF -> the stage is a no-op and the shop path is byte-identical to before it existed.
# Call-time read so the build loop can monkeypatch per run.
EURA_SHOP_CONSTRAINT_ENFORCEMENT = os.getenv("EURA_SHOP_CONSTRAINT_ENFORCEMENT", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_SHOP_BRAND_UNREACHABLE was removed 2026-09-15. A named brand nothing verifies as now ships
# its closest picks, labelled on every card (`closest_to_brand`) and led with in narration — one
# behaviour on both doors. See services/mart/recommend.py (brand fidelity) for the history.

# EURA_SHOP_OPENWEB_PRIMARY (board commerce R2 P1): fix brand-OR-clause dilution. The
# steered query appends ("BrandA" OR "BrandB" ...), and Google Shopping ranks hard on that
# disjunction — drowning the user's style terms (a "rugged cargo pants" ask returns any
# pants from those brands). ON => recommend.py fires the style query open-web WITHOUT the
# OR-list (num=EURA_SHOP_OPENWEB_NUM) so the adjectives lead, then SOFT-RANKS the results
# (vouched/graph brands surfaced first by the shared taste reorder) rather than hard-filtering
# to the allowlist — a hard drop discarded good on-style results on mainstream queries. Falls
# back to the steered query only when the open web returns fewer than EURA_SHOP_OPENWEB_MIN
# distinct items. DEFAULT OFF — ships dark; OFF is byte-identical to the single steered call.
EURA_SHOP_OPENWEB_PRIMARY = os.getenv("EURA_SHOP_OPENWEB_PRIMARY", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
# Fetch size for the primary open-web call. SerpAPI bills per call, not per result, so a
# wider net is free — pull more so the brand post-filter has candidates to keep.
EURA_SHOP_OPENWEB_NUM = int(os.getenv("EURA_SHOP_OPENWEB_NUM", "15"))
# Fall back to the brand-steered query when fewer than this many DISTINCT on-brand items
# survive the post-filter (measured before dislikes/budget, which filter both paths equally).
EURA_SHOP_OPENWEB_MIN = int(os.getenv("EURA_SHOP_OPENWEB_MIN", "3"))

# =============================================================================
# Mart surface (the feedback-only mart — feed + signal intake; CD #200/#202)
# =============================================================================
# EURA_MART_SURFACE_ENABLED gates the PROD-FACING mart surface — the future feed
# route + the signal write-through (typed feedback / explicit positive/negative /
# implicit interest -> taste ledger + saved collection). DEFAULT OFF, same pattern as
# EURA_SHOP_ENABLED: the code merges to main but stays dark in prod until validated.
# The HARNESS MCP tools (mart_mcp `mart_surface`) are the TEST surface and run
# REGARDLESS of this flag (CD #202) — only a prod-facing codepath consults it. The
# prod feed route is not built yet; this is the pre-placed gate so it's wired off from
# day one when it lands. Call-time read so the build-loop MCP can monkeypatch per run.
EURA_MART_SURFACE_ENABLED = os.getenv("EURA_MART_SURFACE_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_INSTRUMENTATION_ENABLED gates the session_activity / engagement writes.
#
# NOTE THE INVERTED DEFAULT. Every other EURA_* flag in this file defaults OFF and is
# flipped on once validated. This one defaults ON, and the difference is not an
# oversight: a dark instrument measures nothing, and the metric it feeds (W4 retention)
# cannot be reconstructed after the fact — every week it stays off is a cohort week
# that is gone. The flag exists as a KILL SWITCH, for the single case where the write
# is found to cost a turn, not as a rollout gate. Do not "fix" it to match its
# neighbours.
#
# Read at call time so it can be monkeypatched per test/run, same as the flags below.
EURA_INSTRUMENTATION_ENABLED = os.getenv("EURA_INSTRUMENTATION_ENABLED", "on").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

# Daily Mart releases are independently gated so schema/revision writes can land before
# candidate generation and promotion are enabled in an environment.
EURA_DAILY_MART_REFRESH_ENABLED = os.getenv("EURA_DAILY_MART_REFRESH_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
MART_CANDIDATE_MAX_AGE_DAYS = int(os.getenv("MART_CANDIDATE_MAX_AGE_DAYS", "7"))
MART_ACTIVE_MAX_AGE_DAYS = int(os.getenv("MART_ACTIVE_MAX_AGE_DAYS", "7"))
MART_RECENT_VIEW_DAYS = int(os.getenv("MART_RECENT_VIEW_DAYS", "30"))
MART_PREFETCH_RECENT_VIEW_DAYS = int(os.getenv("MART_PREFETCH_RECENT_VIEW_DAYS", "14"))
MART_REFRESH_QUIET_MINUTES = int(os.getenv("MART_REFRESH_QUIET_MINUTES", "15"))

# =============================================================================
# Shopify Local Product Index (board #1 — services/shopify/)
# =============================================================================
# SHOPIFY_LOCAL_INDEX_ENABLED gates mixing locally-ingested brand-direct products
# (local_products table) into the per-need feed candidate pool alongside SerpAPI.
# DEFAULT OFF: the code merges to main but stays dark until validated, and — critically
# — the frozen A/B harness (run_spec_set / compare_engines) and shop-eval fixtures stay
# byte-identical with it off (they never set this flag). Call-time read so a build-loop
# MCP / test can monkeypatch it per run. When OFF, the feed path is byte-identical to today.
SHOPIFY_LOCAL_INDEX_ENABLED = os.getenv("SHOPIFY_LOCAL_INDEX_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# SHOPIFY_LANE_GATE_ENABLED (CD board id 43 — "fork A"): gate local injection by TASTE-LANE
# overlap. Only inject a local brand's rows when the persona's taste (spec.user_context
# .taste_identity, resolved to graph taste tags) overlaps that brand's taste_directions. Fixes
# the measured off-lane regression (10-persona sweep, board id 42) where in-graph local leapfrogs
# non-graph SerpAPI on lanes the ~4-6 productive brands don't cover (Kai techwear got heritage
# workwear). Root cause is pre-existing: `_apply_taste_sourcing` uses in_graph (a brand-VOUCHING
# signal) as a proxy for taste-FIT, and cold-start taste is dead (issue 461) so in_graph does all
# the sorting — the gate filters on the thing that's actually broken (taste fit) at INJECTION time,
# before a sort that can't express it. Call-time read so the frozen sweep can A/B ON vs ON+gate.
# Only meaningful when SHOPIFY_LOCAL_INDEX_ENABLED is on.
SHOPIFY_LANE_GATE_ENABLED = os.getenv("SHOPIFY_LANE_GATE_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# SHOPIFY_SHOP_LOCAL_ENABLED (CD board id 52): inject local_products into the CONVERSATIONAL
# (in-chat) shop path (services/mart/recommend.py), SEPARATE from the feed flag
# SHOPIFY_LOCAL_INDEX_ENABLED so the feed flips first and the live voice/coaching shop path flips
# second (higher risk profile). When on, recommend_products wraps its search_fn with
# feed_hook.augment_search_fn(policy=SERP_LEADS) — local enters the pool and competes on merit with
# no positional advantage, flows through the same engine (gender/budget/source-quality/lane-gate/
# _card), and the lane gate still applies via SHOPIFY_LANE_GATE_ENABLED. Call-time read; OFF ->
# the conversational shop path is byte-identical to today.
SHOPIFY_SHOP_LOCAL_ENABLED = os.getenv("SHOPIFY_SHOP_LOCAL_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# SHOPIFY_LOOKS_LOCAL_POLICY (CD board id 37): the LOOKS surface's explicit local-merge policy —
# "serp_leads" (SerpAPI leads, local appended; what is LIVE and the A/B control) or "local_leads"
# (local leads; the A/B alternative, argued to give better set/tier coherence). Read at call time so
# the looks A/B can flip it per run without a restart. Standalone always uses "alternate" (C1) and is
# not affected by this. Only meaningful when SHOPIFY_LOCAL_INDEX_ENABLED is on.
#
# CAVEAT — this measurement is CONDITIONED ON THE CURRENT POOL (board id 39/40). The A/B that
# selected "serp_leads" ran against a local pool of only ~4 productive brands (of the 8 configured;
# the rest returned no in-budget in-category rows). "serp_leads" won because a thin local pool can't
# reliably fill every look role. If the brand count grows materially — e.g. the full-graph recon
# (board id 40) surfaced ~15 more working Shopify endpoints — this measurement is STALE and must be
# RE-RUN, not inherited. A denser, more role-diverse pool could flip the result toward "local_leads".
SHOPIFY_LOOKS_LOCAL_POLICY = os.getenv("SHOPIFY_LOOKS_LOCAL_POLICY", "serp_leads").strip().lower()

# Background shop results older than this (seconds) are dropped rather than narrated —
# prices/listings go stale. Read in MiraController._narrate_pending_shop.
EURA_SHOP_PENDING_TTL_SEC = float(os.getenv("EURA_SHOP_PENDING_TTL_SEC", "120"))

# Hard ceiling on the background shop search itself, so the fire-and-forget task can
# NEVER hang unbounded (defense in depth over the SerpAPI per-request timeout). Read in
# MiraController._fire_shop_search.
EURA_SHOP_SEARCH_TIMEOUT = float(os.getenv("EURA_SHOP_SEARCH_TIMEOUT", "25"))
# THE TEXT DOOR'S CEILING IS LONGER, and only the text door's. A text search that outlives its HTTP
# response is kept alive and revealed on the user's next message (chat_handlers "deferred_text"),
# so cancelling it at 25s threw away exactly the results that reveal exists for. Voice keeps 25s:
# a result spoken 40s later lands after the conversation has moved on, and shop_transport's
# delivery wait is derived from EURA_SHOP_SEARCH_TIMEOUT.
EURA_SHOP_TEXT_SEARCH_TIMEOUT = float(os.getenv("EURA_SHOP_TEXT_SEARCH_TIMEOUT", "40"))

# THE TEXT DOOR'S TWO RESERVES, carved out of the shop_for_item handler budget
# (mira_controller._HANDLER_TIMEOUTS). Text has no second channel, so it waits for the search
# inside the one HTTP response -- but the wait used to be EURA_SHOP_SEARCH_TIMEOUT + 0.5 = 25.5s
# inside a handler that is killed at 25s, so a cold SerpAPI query (prod 2026-09-10: two 11s read
# timeouts, 22.9s) could never be narrated: the search landed 5 products at second 23, the
# coaching model got 2s, the handler died and threw them away.
#
# NARRATION_RESERVE is what the first peek leaves for the coaching model's narration (measured
# 4.7-9.4s). A search that lands inside `budget - NARRATION_RESERVE` is narrated in her voice.
# REVEAL_RESERVE is what the second peek leaves for a canned reveal (no model call): a search that
# lands between the two marks still ships its products, with a plain line instead of a narrated
# one. Past the second mark, the turn deflects as before. Read in chat_handlers._handle_shop_for_item.
EURA_SHOP_TEXT_NARRATION_RESERVE_SEC = float(os.getenv("EURA_SHOP_TEXT_NARRATION_RESERVE_SEC", "11"))
EURA_SHOP_TEXT_REVEAL_RESERVE_SEC = float(os.getenv("EURA_SHOP_TEXT_REVEAL_RESERVE_SEC", "2.5"))


# EURA_MART_REGISTER_TOWARD (brand-diversity H2): give the register axis a POSITIVE half, so a
# candidate whose own title claims a style register the user is moving toward can earn taste
# tier +1 regardless of whether its brand is curated.
#
# MEASURED 2026-08-28 (G0), 649 candidates over 102 real pools: not one reached tier +1. Both
# shipped scoring axes are graph-keyed — the brand axis via `_score_slug` (empty off-graph), the
# lane axis via `_graph_brand_index` (curated rows only) — so an off-graph candidate scores 0.0 by
# construction. With everything tied at tier 0 and 92% also tied at retailer_rank 0, the sort had
# no discriminating information and the winner was whoever held `i = 0`. Membership was not
# outranking merit; there was no merit to outrank.
#
# The register axis keys on what the CANDIDATE claims rather than on who sells it, which is why it
# is the one term that behaves identically on a vouched brand and an unknown merchant.
# EURA_MART_MAX_PER_BRAND_ONE (brand-diversity B7): cap the STANDALONE mix at one card per
# brand instead of two.
#
# 2 of 8 standalone slots is a licensed 25% share. MEASURED over six live drops on 2026-08-27,
# Taylor Stitch held 16.7% of standalone cards in every arm — production, tier2-off, and all
# diversity flags on — identical to three significant figures. The widening levers added brands
# at the TAIL and did not touch the head, and head concentration is the complaint this workstream
# started from.
#
# LAST AND CONDITIONAL, per the sequencing: it treats the symptom rather than the cause, it
# reaches only the ~67% of cards that are standalone (look items never pass through
# `feed_blend._admit`), and it costs feed size against the `garment_cap` shortfalls already
# firing on 2 of 8 needs. Worth having; not worth leading with.
# EURA_MART_STOREFRONT_DEPTH (brand-diversity B5): demote THIN storefronts one tier in
# `engine._retailer_rank`, between clean/brand-direct(0) and the discount band.
#
# WHY IT SHIPS WITH THE WIDENING AND NOT AFTER. The off-graph brands that leak in today have
# their own concentration: `827 Outpost` — a thin single-product storefront — appeared in 3 of 6
# personas and is 12.5% of LOOK cards, tied for the most-shown brand on that half. Widening
# retrieval without this makes the visible result more 827 Outpost rather than more Schott.
#
# A DEMOTE, NEVER A DROP, and deliberately NOT via `classify_source`: 827 Outpost is thin, not
# junk, and folding "shallow catalogue" into the junk/legitimacy classifier would degrade an
# axis that is load-bearing for scam and P2P handling. Different question, different mechanism.
# It also has to live in the RANK rather than the blend, because look items never pass through
# `feed_blend._admit` (they carry no brand cap at all) but do go through the engine's sort.
EURA_MART_REGISTER_TOWARD = os.getenv("EURA_MART_REGISTER_TOWARD", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_MART_RATIONALE_CATEGORY_LEVEL (board 47, Wahab ruling — fix option c).
#
# THE DEFECT. A need's `rationale` is written by the LLM BEFORE any product exists
# (`need_generator._to_spec`), copied verbatim onto the card, and never re-read. A generated need
# carries `constraints={"currency": "USD"}` and nothing else, so an attribute like "camel" or
# "fine merino" lives in exactly two places: the QUERY, which is a retrieval BIAS that SerpAPI and
# Catalog are free to ignore, and the RATIONALE, which is a PROMISE to the user. MEASURED across
# two arms of a cole drop: promises the product then contradicted on garment subtype, colour and
# pattern, and 18 fabric promises the deterministic classes could not even check.
#
# THE FIX, and it is the cheap half of the three that were scoped. Not constraining retrieval
# (which empties pools — the reason colour was left unconstrained in the first place), and not
# rewriting the rationale after selection (which is the expensive one and touches coaching voice).
# Just stop promising what retrieval was never asked to enforce: say why this CATEGORY suits his
# taste, not which exact attributes will arrive.
#
# THE QUERY IS UNTOUCHED AND MUST STAY THAT WAY. "waxed cotton field jacket" is still the search
# string; only the sentence the user reads stops repeating it. Narrowing the query would trade a
# copy defect for a retrieval one.
#
# DEFAULT ON, which departs from the workstream's own "every step gets its own flag, default off"
# rule. Deliberate and flagged on the board: Wahab ruled this SHIPS for TestFlight, so a default-off
# flag would mean it does not. The flag exists so it stays a one-env-var revert, not so it stays
# dark.
EURA_MART_RATIONALE_CATEGORY_LEVEL = os.getenv("EURA_MART_RATIONALE_CATEGORY_LEVEL", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

EURA_MART_MAX_PER_BRAND_ONE = os.getenv("EURA_MART_MAX_PER_BRAND_ONE", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


# Gate 4c — SOURCE-CONFIDENCE FLOOR ON ACCESSORY ROLES.
#
# Accessories are ~19% of cards (28% with footwear) and run at 0.60 graph coverage against
# garments' 0.90 — Boots N Bags Heaven watches, Dutyman® police duty belts, a StrapsCo strap
# filling a watch role.
#
# THE REAL BLOCKER IS NOT A BROKEN CLASSIFIER. `classify_source` works as written; the tier
# system has NO POSITIVE CLASS. `unclassified` is the documented fallthrough — domains.py says
# "a shop nobody has ever heard of reads identically to Taylor Stitch" — and it was 98.4% of
# the run, mostly legitimate DTC (Taylor Stitch 119 cards, Buck Mason 84, Alex Mill 76). So the
# floor cannot be built on tiers alone and leans on the brand-graph vouch as its positive
# signal, with the 241-merchant tail (138 appearing exactly once) going to curation.
EURA_MART_ACCESSORY_SOURCE_FLOOR = os.getenv("EURA_MART_ACCESSORY_SOURCE_FLOOR", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Gate 4d — WHAT `channel_condition: vintage` IS ALLOWED TO UNBLOCK. A FOUNDER RULING.
#
# finn ("nothing pristine") and nina ("secondhand and vintage finds") can only be satisfied
# from the sources source-quality filtering blocks, and the genuinely correct items in their
# runs are precisely the blocked ones — 90s Carhartt carpenter pants, a vintage 80s leather
# midi skirt. Meanwhile a resale listing leaked through anyway in finn's thumbs-up drop 1, so
# the floor is not airtight today either. Interview #4 (Ben) thrifts exclusively, so this is
# not a synthetic-persona problem.
#
#   "none"      (default) C — the segment is unservable pre-TestFlight. finn and nina report
#               the intent UNSERVABLE rather than being silently substituted, which is still
#               strictly better than today.
#   "curated"   A — authenticated resale only (Grailed, The RealReal, StockX, GOAT). The floor
#               holds everywhere else. Narrower than what they asked for.
#   "all"       B — junk resale too (eBay, Poshmark, Depop, Vinted), scoped to a vintage
#               intent. Serves the segment properly; reopens the floor for those personas.
#
# CC does not pick. The mechanism is built so all three are this one value.
EURA_MART_VINTAGE_UNBLOCK = os.getenv("EURA_MART_VINTAGE_UNBLOCK", "none").strip().lower()

# Gate 4a — ITEM-LEVEL HARD AVOIDS, because a brand tag cannot express a fit.
#
# dev rejects slim fits and received Rogue Territory's Strider — RgT's slim taper — in the seed
# and ten of twelve subsequent drops. elena rejects oversized and distressed and received a
# Filson Women's UNCONSTRUCTED Wool Blazer and a Faherty Inlet KNIT Blazer every drop. The
# graph's vocabulary is brand- and lane-shaped, so it can express "less streetwear" and cannot
# express "nothing tight": a fit avoid is accepted from the user, stored, and silently
# unenforced, and the log has said so on every drop.
#
# This lane matches on what the product CLAIMS about itself (title and attributes) rather than
# on its brand, and every rejection it makes carries a reason.
EURA_MART_HARD_AVOIDS = os.getenv("EURA_MART_HARD_AVOIDS", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Gate 3b — STRUCTURED INTENT COMPILER.
#
# Today a taste sentence reaches the graph through `brand_gate._parse_taste`, a pure substring
# scan over a hardcoded alias table. Ten of sixteen personas' sentences resolved to NO lane at
# all, and the ones that resolved are the ones whose wording happened to match the graph's own
# tags. The mechanism across all sixteen is loss of the MODIFIER: "British heritage" becomes
# American workwear, "Italian tailoring" becomes refined American menswear, "architectural
# black" becomes anything asymmetric.
#
# Nine of those ten are ROUTING failures, not coverage ones — elena's The Frankie Shop, luca's
# Todd Snyder and A.P.C., richard's Buck Mason and Sunspel, omar's Cotopaxi are all already in
# the pool. Only hana is genuine coverage (graph_brand_share 0.0000 across all three control
# drops). So this compiles the sentence better; it does not touch the graph.
EURA_MART_INTENT_COMPILER = os.getenv("EURA_MART_INTENT_COMPILER", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


EURA_MART_STOREFRONT_DEPTH = os.getenv("EURA_MART_STOREFRONT_DEPTH", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_MART_DISABLE_SCORE_DECAY (R3 Pass E, Step 5): pin score decay OFF so a run is not a function
# of the wall clock. Same precedent and same reason as the reasoner's OFFLINE_DISABLE_DECAY.
#
# Validation is 5-runs-averaged. Read-time decay makes feed output clock-dependent, so two runs
# minutes apart differ by a hair and a comparison arm taken tomorrow differs by more — unreproducible
# in exactly the metric the protocol averages to stabilise. DEFAULT OFF (decay is live); set it on
# for offline comparison runs and frozen-fixture replays.
EURA_MART_DISABLE_SCORE_DECAY = os.getenv("EURA_MART_DISABLE_SCORE_DECAY", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_MART_LOOK_SERVE_NOTHING (R3 Pass F, item 5b): lead a drop with NO look when every surviving
# look candidate sits in a lane the user has ELIMINATED.
#
# G9 is ratified — tags demote, never drop — and the look count is a ceiling, so the sort always
# ships something. For a user with a single candidate that means saying "stop showing me workwear"
# and receiving the workwear look anyway, because it is the only one left. This is M1 (ship short
# rather than ship what was not asked for) applied to the look half; the standalone mix still fills
# the drop, nothing is persisted as blocked, and a later positive brings the look back.
#
# DEFAULT ON since 2026-08 — the founder sign-off this was waiting for, taken as part of the
# look/grid decoupling. Two things changed that make it load-bearing rather than optional:
#
#   1. Look SELECTION became a ranking over the whole pool instead of a filter. That was the fix
#      for a slot going unfilled because nothing was eligible for it — but it also means an
#      unmatched look (score 0.0) is now a legitimate candidate, and with only four authored looks
#      a user outside all four lanes would otherwise be served a wrong one every drop. This floor
#      is the bar that replaces the membership gate: every candidate at or below 0.0 -> no strip.
#   2. The look strip no longer costs the grid anything. "Visibly thinner" was the reason to
#      hesitate, and it was the right reason while a missing look could not be compensated. The
#      grid is now independent and fills to `MART_STANDALONE_COUNT` either way, so the cost of
#      withholding is one editorial card rather than a thin drop.
#
# The env var still overrides, so it can be turned back off without a deploy.
EURA_MART_LOOK_SERVE_NOTHING = os.getenv("EURA_MART_LOOK_SERVE_NOTHING", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


# --- Retrieval engine selection (CD board id 13/14) ----------------------------------------
# EURA_RETRIEVAL_ENGINE picks which engine the mart retrieves products from.
#
#   serpapi  DEFAULT. Today's behaviour, byte-identical. This is also the ROLLBACK value —
#            because it is the default, an unset variable and a fresh environment are both
#            already rolled back. No code change, no redeploy dependency, no data reversal.
#   hybrid   THE SHIPPING MODE. Shopify Catalog primary for vouched brands that resolve
#            first-party, SerpAPI fallback for non-resolved brands, guard-thinned needs and
#            off-graph queries. This is a routing change, not a replacement.
#   catalog  Catalog only, NO fallback. Exists ONLY so the contract test and compare_engines
#            can isolate one engine. NEVER a production value — a need with no resolved brand
#            returns empty rather than falling back.
#
# Deliberately independent of every SHOPIFY_* and EURA_SHOP_* flag: none of them are read by
# the retrieval layer, so the local-index and shop flags can move without touching the engine.
# Call-time read so a test or build-loop can monkeypatch it per run.
EURA_RETRIEVAL_ENGINE = os.getenv("EURA_RETRIEVAL_ENGINE", "serpapi").strip().lower()

# Shopify Catalog credentials. The MCP endpoint is ONE canonical public URL — it is not
# per-developer and nothing needs copying out of the Dev Dashboard. The dashboard's "Copy URL"
# belongs to a SAVED catalog, which we deliberately do not use: saved filters act as a boundary
# that cannot be widened at request time, so a saved catalog would silently cap coverage at our
# own config rather than measuring Shopify's index.
SHOPIFY_CATALOG_CLIENT_ID = os.getenv("SHOPIFY_CATALOG_CLIENT_ID", "").strip()
SHOPIFY_CATALOG_CLIENT_SECRET = os.getenv("SHOPIFY_CATALOG_CLIENT_SECRET", "").strip()
SHOPIFY_CATALOG_MCP_URL = os.getenv("SHOPIFY_CATALOG_MCP_URL", "").strip()

# EURA_CATALOG_TAXONOMY_FILTER (Commit 0 spike): send filters.categories with the Shopify
# taxonomy id matching the need category. MEASURED: this kills silhouette substitution at the
# API level — a chelsea-boot query against a brand with no boots returns 0 instead of sneakers,
# and a belt query returns 0 instead of trousers. An honest empty is detectable and routes to
# the SerpAPI fallback; a plausible wrong product is not detectable by anything downstream.
# ON by default because off means shipping the known-bad behaviour.
EURA_CATALOG_TAXONOMY_FILTER = os.getenv("EURA_CATALOG_TAXONOMY_FILTER", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_CATALOG_GUARD_ENABLED: the silhouette guard. Demoted from load-bearing to BACKSTOP by
# the taxonomy filter above — it now only catches what the taxonomy filter cannot (a need
# category with no taxonomy mapping, or a merchant who mis-categorised their own product).
# Kept ON and kept tested: a false flag silently drops a good product, which is the dangerous
# direction, so it stays narrow rather than clever.
EURA_CATALOG_GUARD_ENABLED = os.getenv("EURA_CATALOG_GUARD_ENABLED", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_CATALOG_MIN_SURVIVING: below this many surviving products, a need falls back to SerpAPI
# (Branch B). The Catalog survivors are KEPT as additional candidates rather than discarded —
# they passed the guard, there were simply too few, and throwing away measured-good products to
# hit a count is strictly worse. NOTE: this rule was proposed by CC and is pending ratification.
EURA_CATALOG_MIN_SURVIVING = int(os.getenv("EURA_CATALOG_MIN_SURVIVING", "3"))

# EURA_CATALOG_BRAND_THINNESS / EURA_CATALOG_MIN_BRANDS (brand-diversity B1).
#
# `EURA_CATALOG_MIN_SURVIVING` counts PRODUCTS, and that is the hole. A need gated to one
# routable brand that comes back with ten of that brand's shirts is never "thin", so Branch B
# never fires and the need ships from a one-brand pool. MEASURED 2026-08-27 over 162 persona x
# category cells: 19 cells (12%) resolve to exactly ONE routable brand and 67 (41%) to two or
# fewer; per-need over six live drops, 40 of 88 gated needs (45%) were gated to <=2 brands.
#
# THRESHOLD IS 2, NOT 3, DELIBERATELY. 2 reaches the single-brand cells, where the pool is
# structurally saturated and no downstream rerank can help. 3 would fire on all 67 <=2-brand
# cells — that is the dual-call lever's trigger population (EURA_CATALOG_DUAL_CALL), so setting
# it here would do that lever's job at this lever's risk level and without its merge discipline.
#
# The companion half of B1 lives at the Branch B backfill call site: that `_serp` re-imposed the
# same brand OR-filter the fallback exists to escape. See catalog_retriever._serp callers.
EURA_CATALOG_BRAND_THINNESS = os.getenv("EURA_CATALOG_BRAND_THINNESS", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
EURA_CATALOG_MIN_BRANDS = int(os.getenv("EURA_CATALOG_MIN_BRANDS", "2"))

# EURA_CATALOG_DUAL_CALL (brand-diversity B3) — turn the tier-1 gate from a WALL back into a BIAS.
#
# `router.resolve_shop_gids` intersects the gate's <=6 selected brands with the 65 graph rows
# carrying a `shopify_gid`, and the Catalog call is then scoped `shops=[those gids]`. The response
# is 100% curated brands BY CONSTRUCTION — there is no ranking stage to blame, the other brands
# were never candidates. MEASURED: 83% of needs route this way, to a mean of 2.73 brands.
#
# VARIANT B, not A: the ungated call is issued only where the gated pool is <=2 brands (45% of
# routed needs), not for every routed need. Costed on LATENCY rather than dollars — the Catalog
# ceiling is ~1.8 calls/sec enforced process-wide by catalog_client._SHARED_LIMITER (Shopify's
# limit is per ACCOUNT), so variant A would take the drop from ~14.5 to ~29 serialised calls and
# cut process-wide drop throughput from ~7.5/min to ~3.7/min. Variant B lands at ~21 (~5.1/min).
EURA_CATALOG_DUAL_CALL = os.getenv("EURA_CATALOG_DUAL_CALL", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_CATALOG_TIER2_UNGATED (R4 Pass B, Marcus's three-tier waterfall ruling): when the
# GID-gated Catalog call cannot serve a need, broaden to an UNGATED Catalog call on the same query
# before reaching for SerpAPI. Tier 1 is the vouched-brand call, tier 2 is 2M+ Shopify merchants on
# the query text alone, tier 3 is SerpAPI and exists only for brands that are not on Shopify at all.
#
# WHY: measured on the Marcus re-run, the whole 10-drop arc shipped 24 DISTINCT BRANDS, one of them
# on 14 cards against a `max_per_brand` of 2, and `brand_cap` appears in 7 of 10 drops'
# short-reasons. Filling 7 slots at 2-per-brand needs at least 4 on-lane brands and the graph holds
# 28 in total, of which a steered set of 6 typically has 1-4 that are Catalog-routable. The feed is
# not short of PRODUCTS, it is short of distinct BRANDS, and the gate is the only door under hybrid.
#
# DEFAULT OFF. Merges dark exactly as the hybrid retriever did, so it reaches main before it reaches
# a feed and the frozen A/B arms stay byte-identical.
EURA_CATALOG_TIER2_UNGATED = os.getenv("EURA_CATALOG_TIER2_UNGATED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_MART_F4_CATALOG_ADJACENCY (R5 Pass F, F4 — Marcus's ruling at board id 33): when a user asks
# "who else makes things like X" and X is NOT one of the graph's 109 brands, read a lane off X's
# products in the Shopify Catalog and answer with graph brands that match it, instead of declining.
#
# DEFAULT ON, unlike the tier-2 flag above, and the difference is deliberate. Tier 2 changes what
# every need retrieves; this fires only on an off-graph adjacency ask, which is a rare turn, and it
# can only replace a decline with an answer — there is no drop it can make worse. Shipping it dark
# would mean no validation arc ever exercises it.
#
# WHAT THE FLAG IS ACTUALLY FOR: latency. Board id 34 named the Catalog call's cost as the one thing
# the plan could not settle on paper, and it gates the inline-versus-deferred choice. The resolver
# stamps `latency_ms` on every call so the first arc measures it; if that number is bad, this turns
# the path off without reverting a commit. An unconfigured Catalog client no-ops regardless.
EURA_MART_F4_CATALOG_ADJACENCY = os.getenv("EURA_MART_F4_CATALOG_ADJACENCY", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# EURA_CATALOG_ACCESSORIES_SERP: route accessory needs straight to SerpAPI without spending a
# Catalog call. Measured: accessories failed 3 of 3 feed runs, same shape every time, because
# accessory inventory is thin at DTC menswear brands so a belt query returns whatever the shop
# stocks heavily (trousers, suit jackets). Flippable if brand-graph accessory coverage improves.
EURA_CATALOG_ACCESSORIES_SERP = os.getenv("EURA_CATALOG_ACCESSORIES_SERP", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


# =============================================================================
# Visual reference cards (services/mart/reference_card.py)
# =============================================================================
# EURA_VISUAL_CARDS_ENABLED gates the lightweight reference card Eura shows when she
# NAMES a piece mid-coaching ("a camp collar shirt would work here") — image + item
# name only, no price, no shop CTA. Deliberately INDEPENDENT of EURA_SHOP_ENABLED:
# this is a comprehension aid, not commerce, and the two should be able to ship and
# roll back separately. DEFAULT OFF. Call-time read (mirrors EURA_SHOP_ENABLED) so a
# flip takes effect on the next request rather than the next deploy.
EURA_VISUAL_CARDS_ENABLED = os.getenv("EURA_VISUAL_CARDS_ENABLED", "").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# First-class outfit creation and its coordinated visual surface. Both are read
# at request/promotion time so an operational rollback takes effect without a
# deploy. The board remains inert unless visual reference cards are enabled.
EURA_CREATE_OUTFIT_ENABLED = os.getenv("EURA_CREATE_OUTFIT_ENABLED", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
EURA_LOOK_BOARD_ENABLED = os.getenv("EURA_LOOK_BOARD_ENABLED", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)

# Coordinated outfit retrieval is the shipped default. The environment variables
# remain only as an immediate operational rollback, consistent with the other
# runtime flags in this module.
EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED = os.getenv("EURA_OUTFIT_BATCH_RETRIEVAL_ENABLED", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
EURA_OUTFIT_CATALOG_FILL_ENABLED = os.getenv("EURA_OUTFIT_CATALOG_FILL_ENABLED", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
EURA_OUTFIT_CATALOG_FILL_TIMEOUT_SEC = float(os.getenv("EURA_OUTFIT_CATALOG_FILL_TIMEOUT_SEC", "1.8"))
EURA_OUTFIT_CATALOG_FILL_MAX_CALLS = int(os.getenv("EURA_OUTFIT_CATALOG_FILL_MAX_CALLS", "2"))
EURA_OUTFIT_VISUAL_CACHE_TTL_SEC = int(os.getenv("EURA_OUTFIT_VISUAL_CACHE_TTL_SEC", "86400"))


# =============================================================================
# Complementary-search coaching path (controller/handlers/selection_handlers.py)
# =============================================================================
# EURA_COMPLEMENTARY_COACHING gates the REROUTE only — "what goes with this?" over a photo
# answering through the coaching path (one cheap vision read -> fashion knowledge layer)
# instead of the segmentation + FashionCLIP + closet-vector-search pipeline that preceded it.
#
# DEFAULT ON. The flag exists so a bad week can be undone without a deploy, the way
# CV_NONWORN_MODEL and EURA_SHOP_SOURCE_QUALITY can. It does NOT restore the old pipeline —
# that code is gone, and it measured 117s on a real prod turn (2026-09-02) while returning
# zero results. OFF simply skips the frame read, so the turn is the frame-blind coaching
# answer the no-frame arm has always given. Call-time read (mirrors EURA_VISUAL_CARDS_ENABLED)
# so a flip takes effect on the next request rather than the next deploy.
EURA_COMPLEMENTARY_COACHING = os.getenv("EURA_COMPLEMENTARY_COACHING", "on").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


# ---------------------------------------------------------------------------
# Shop-context continuity (2026-09-01)
# ---------------------------------------------------------------------------
# She loses the subject between turns. One 41-minute prod session, three repeats in eight minutes:
#
#   USER: Can you find me some that are less than 70 bucks   -> hoodies, correctly
#   USER: Less than 30                                       -> "What are you hunting for?"
#   USER: Hoodies less than 30                               -> hoodies, again
#
#   USER: Can you find me some pieces like this?             -> "What are you hunting for?"
#         (five cards from the previous turn still on screen)
#
#   USER: Anything streetwear really                         -> streetwear
#   USER: Lets look for more hoodies                         -> merino travel hoodies
#   USER: This isn't really streetwear anymore                -> an essay about streetwear
#   USER: I just want streetwear hoodies                     -> the same $15 hoodie again
#
# Four behaviours behind this flag, all reading one bounded predicate
# (`SessionState.shop_context_fresh`): budget follow-through, deictic referents, the carried
# aesthetic, and routing a correction of the picks back into search instead of into coaching.
#
# Detector-ships-always, behaviour-behind-the-flag, default OFF — the same discipline as
# EURA_SOCIAL_MODE above. The logging (`stage=reroute |
# reason=shop_correction`, `carrying aesthetic`, `deictic ... resolved`) runs regardless, so the
# rate is observable in Railway before the behaviour changes for anyone.
#
# Read at CALL time via `_shop_continuity()`, not at import, so it can be flipped in a shell or a
# test without a reimport — mirrors `_shop_enabled()`.
EURA_SHOP_CONTINUITY = os.getenv("EURA_SHOP_CONTINUITY", "").strip().lower() in ("1", "true", "yes", "on")


# EURA_SOCIAL_MODE (Phase 3): let a social bid stop commerce for a couple of turns.
#
# `commerce_active`'s PROACTIVE OFFER rule renders on EVERY coaching turn, small_talk included,
# and nothing suppressed it. Prod 2026-08-31: "I love you" -> "Love you too, now let's find you
# some shorts"; "No." -> shorts again; it took a third turn ("No, I want to talk to you a little")
# to be heard, while the affect stream read uncomfortable throughout.
#
# The TRIGGER runs regardless and logs [PIPELINE] stage=social_mode, so the rate is observable
# before the prompt changes. This flag gates only the `commerce_cooldown` prompt section.
EURA_SOCIAL_MODE = os.getenv("EURA_SOCIAL_MODE", "").strip().lower() in ("1", "true", "yes", "on")


# EURA_SHOP_SELLER_FIDELITY (Phase 5c): a brand claim must be backed by the SELLER, not the title.
#
# `recommend._brand_match` searches brand + source + title, so a Goodwill listing titled "H&M
# Men's Origami Print Shirt" reads as on-brand. Prod 2026-08-31 shipped five such cards for "find
# me some H and M items" — every one branded H&M, every one sold by somebody else.
#
# Three tiers, not a boolean (services/mart/first_party.seller_tier): a boolean "the seller must BE
# the brand" would reject an SSENSE-sold Our Legacy shirt to stop Goodwill. Ranks always, drops
# resale only when the pool still has picks without it.
#
# DEFAULT ON as of 2026-09-04, forced by the (since removed, 2026-09-15) EURA_SHOP_BRAND_UNREACHABLE,
# which returned zero cards when NOT ONE product verified as the named brand — but the verification underneath it is `_brand_match`,
# which reads brand + source + TITLE. A tier-2 resale row titled "Zara Men's Wide Leg Trouser"
# from `wear-forward.myshopify.com` therefore VERIFIES, which both keeps the wrong-brand product
# and suppresses the unreachable verdict that would have told the user the truth (the hazard
# `recommend._brand_match` names in its own docstring). `seller_tier` classifies that exact row
# `unverified_or_resale` and drops it — but only with this on, so the honest verdict was gated
# behind a flag while the thing that needs it was not.
#
# Sequenced deliberately after the brand-restore fix on the same day: that fix stops the brand
# being dropped from the query, so `_named_query_brands` is non-empty far more often and this
# whole block went from rarely reached to routinely reached. More traffic through a check whose
# accept is too loose is a reason to tighten it, not to leave it.
EURA_SHOP_SELLER_FIDELITY = os.getenv("EURA_SHOP_SELLER_FIDELITY", "1").strip().lower() in ("1", "true", "yes", "on")


# EURA_SHOP_MEASUREMENT_REPORT (Phase 6): verify a stated measurement, or say you could not.
#
# Prod 2026-08-31: "Can you find me shorts that are five inches in seam?" -> the need reduced to
# `shorts`, nothing checked an inseam, and she answered "Two Champion options worth looking at"
# with no hedge. `_query_constraints` extracted no numbers at all.
#
# DEFAULT ON, unlike every other flag in this file, because this pass cannot make a result worse:
# it ranks verified matches first and reports what it could not confirm, and only drops a mismatch
# when a verified match exists to drop toward. Deliberately SEPARATE from
# EURA_SHOP_CONSTRAINT_ENFORCEMENT, which is default-OFF and unset in prod — turning that on to
# reach measurements would enable colour/material/slot drops that have never run against live
# traffic, four behaviour changes on one flip.
EURA_SHOP_MEASUREMENT_REPORT = os.getenv("EURA_SHOP_MEASUREMENT_REPORT", "1").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


# EURA_CATALOG_TAXONOMY_PARENT_RETRY: retry a zero-result tier-1 Catalog call one taxonomy level up.
#
# Measured against Champion's own Shopify shop, 2026-08-31: taxonomy_ids=['aa-1-13-14'] (the
# Sweatshirts LEAF we ask for) returns 0 rows, while ['aa-1-13'] (Tops, its parent) returns 10 —
# real "Powerblend Crewneck Sweatshirt" products in Champion's own store. The merchant tagged at
# the parent and never went a level deeper, which is ordinary; the leaf is optional.
#
# The cost of the zero was not a thin result, it was the wrong lane: Branch B read it as "this
# brand has no stock" and broadened to the UNGATED tier-2 search, which for "champion sweatshirt"
# is university bookstores and licensed-merch printers. Five shipped.
#
# DEFAULT ON, because it can only fire when the leaf returned NOTHING — it cannot make a non-empty
# result worse, and it costs one Catalog call (not a SerpAPI call) on a path that was about to make
# one anyway. Grep `taxonomy_parent_rescued` for how often it saves a shop.
EURA_CATALOG_TAXONOMY_PARENT_RETRY = os.getenv("EURA_CATALOG_TAXONOMY_PARENT_RETRY", "1").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


# EURA_SHOP_DEFER_LINKS: return shop cards before resolving their retailer links.
#
# `resolve_retailer_links` costs one extra SerpAPI call PER CARD — ~2.3s of the 10.6s measured
# above — and it only affects where a TAP goes. Narration needs brand, title and price, none of
# which it touches. Deferring it puts the cards on screen ~2.3s sooner at the cost of a brief
# window where tapping opens Google's interstitial rather than the retailer.
#
# The cards are never link-LESS in that window — every row already carries the Google URL and it
# works; resolution only upgrades it to the retailer's own. DEFAULT ON; set to 0/false to go back
# to resolving inline before the cards are sent.
EURA_SHOP_DEFER_LINKS = os.getenv("EURA_SHOP_DEFER_LINKS", "on").strip().lower() in ("1", "true", "yes", "on")

# EURA_SHOP_RESOLVE_DEADLINE_SEC: how long a card reveal waits for retailer-link resolution.
#
# Resolution is a second SerpAPI call per surfaced card (~1.2s measured; the shopping response
# carries NO merchant URL — probed 2026-09-01, the only links on a row are Google's interstitial
# and SerpAPI's own pre-built follow-up URL, so the second call is the designed path, not a
# workaround). It starts the moment the search completes and runs concurrently with the coaching
# LLM's ~4.5s, so by the time she has words to say the links are normally already real.
#
# This is the ceiling for the day they are not. On a miss the cards are revealed with Google links
# and patched silently when the resolve lands — cards LATE is the bug we just fixed, cards ugly for
# a moment is not. 3s leaves headroom over the measured 1.2s without ever being felt.
EURA_SHOP_RESOLVE_DEADLINE_SEC = float(os.getenv("EURA_SHOP_RESOLVE_DEADLINE_SEC", "3.0"))
