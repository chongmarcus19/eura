"""
Mira Backend API - Main Application

FastAPI application for the Mira AI Fashion Assistant.
Provides RESTful API endpoints for authentication, closet management,
outfit generation, and AI-powered fashion conversations.
"""

import logging
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.auth import get_current_user_optional
from api.errors import format_validation_message

# Load environment variables
env_path = Path(__file__).parent.parent / ".env"
load_dotenv(env_path)

# Register HEIC/HEIF support for PIL (iPhone gallery images are HEIC)
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:
    pass

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# Add rotating file handler to prevent unbounded log growth
from logging.handlers import RotatingFileHandler

_log_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "backend.log")
_file_handler = RotatingFileHandler(_log_file, maxBytes=50 * 1024 * 1024, backupCount=5)
_file_handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s"))
logging.getLogger().addHandler(_file_handler)

# Strip credentials out of log records before anything writes them. The sidecar carries the
# user's JWT as a query param, and uvicorn's access log writes the request line verbatim —
# so every connect wrote a live token into Railway's logs and into the file handler above.
# Installed here to cover this module's handlers, and AGAIN at startup because uvicorn
# configures its own loggers after this import. See api/log_redaction.py.
from api.log_redaction import install as _install_log_redaction

_install_log_redaction()

# Initialize Sentry (after logging so we can see the confirmation)
import sentry_sdk

# WHY THE ENVIRONMENT DEFAULT IS NOT "production". It was, and a laptop run with
# backend/.env loaded therefore reported INTO the production Sentry project, LABELLED
# production. On 2026-08-21 that paged a founder with "MISSING ANTHROPIC_API_KEY" and
# "4 of 4 production env vars are missing" — from someone testing a new startup check
# locally. Prod was fine the whole time; all four vars are set, and two of them are
# fatal-if-absent, so the server could not have booted without them.
#
# An alert channel that cries wolf stops being read, and the one time it is real you
# skim past it. So: default to development and let Railway state production
# explicitly. The frontend has always done this (App.tsx derives it from __DEV__ and
# sets enabled: !__DEV__) — this is the backend catching up, not a new idea.
from api.sentry_env import resolve_sentry_environment

_sentry_dsn = os.getenv("SENTRY_DSN", "")
_sentry_env = resolve_sentry_environment()
if _sentry_dsn:
    from api.log_redaction import before_send as _sentry_before_send

    sentry_sdk.init(
        dsn=_sentry_dsn,
        environment=_sentry_env,
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_RATE", "0.2")),
        send_default_pii=False,
        # audit K3. send_default_pii=False governs what the SDK ATTACHES (headers,
        # cookies, user ip); it does nothing about a credential sitting inside an
        # exception's own message. Sentry builds its event from record.exc_info, which
        # neither the log filter nor the log formatter ever sees, so this is the only
        # place that covers it. See api/log_redaction.before_send.
        before_send=_sentry_before_send,
    )
    logger.info("Sentry error monitoring enabled (environment=%s)", _sentry_env)

# Validate critical environment variables
_jwt_secret = os.getenv("JWT_SECRET_KEY", "")
if not _jwt_secret:
    raise RuntimeError("JWT_SECRET_KEY is not set — refusing to start")

_openai_key = os.getenv("OPENAI_API_KEY", "")
if not _openai_key:
    raise RuntimeError("OPENAI_API_KEY is not set — refusing to start")

# Validate database config is explicitly set
if not os.getenv("DATABASE_URL", "") and not os.getenv("DB_HOST", ""):
    logger.warning("Neither DATABASE_URL nor DB_HOST set — using local defaults")

# Import routes
from api.routes import (
    auth_router,
    bridge_router,
    color_analysis_router,
    conversation_router,
    feedback_router,
    hume_router,
    mart_router,
    marts_admin_router,
    marts_router,
    onboarding_router,
    photo_grading_router,
    pinterest_router,
    pmf_router,
    profile_router,
    style_signals_router,
    tracking_router,
    user_router,
    visual_qa_router,
    voice_router,
    waitlist_router,
)


# Config a production deploy needs, and what breaks without each one. Kept here
# rather than scattered across the modules that read them, because the failure this
# exists to catch is nobody being able to SEE the whole list at once.
#
# WHY THIS ONLY WARNS. On 2026-08-20 the CLM endpoint was made to fail closed
# without CLM_API_KEY. That was right, and it took Eura's voice down for hours:
# the key had never been set in Railway, so every turn 503'd. The lesson is not
# "don't validate" — it is that a config rule written from the source and never
# checked against the deployment breaks the deployment. So this REPORTS first.
# Turn EURA_STRICT_ENV=1 on once the list has been reconciled with Railway, and
# missing config becomes a failed deploy instead of a working deploy that cannot
# serve — which is the failure mode worth having.
_PRODUCTION_ENV: tuple[tuple[str, str], ...] = (
    ("CLM_API_KEY", "the voice path refuses every turn (verify_clm_auth fails closed)"),
    ("JWT_SECRET_KEY", "no auth at all — already fatal via validate_jwt_config"),
    ("OPENAI_API_KEY", "camera scoring and the reasoner's terra layers"),
    ("ANTHROPIC_API_KEY", "the coaching model (Sonnet) — she cannot answer"),
)


def _report_missing_env() -> None:
    """Name the config this deploy is missing, once, at startup.

    Never raises unless EURA_STRICT_ENV=1. A boot that half-works is worse than one
    that fails, but a boot that fails on a list nobody has reconciled is worse still.
    """
    if os.getenv("ENVIRONMENT", "").lower() != "production":
        return

    missing = [(name, why) for name, why in _PRODUCTION_ENV if not os.getenv(name, "").strip()]
    if not missing:
        logger.info("[CONFIG] all %d production env vars present", len(_PRODUCTION_ENV))
        return

    for name, why in missing:
        logger.error("[CONFIG] MISSING %s — %s", name, why)
    logger.error(
        "[CONFIG] %d of %d production env vars are missing. The server is starting anyway; "
        "set EURA_STRICT_ENV=1 to make this a failed deploy instead.",
        len(missing),
        len(_PRODUCTION_ENV),
    )
    if os.getenv("EURA_STRICT_ENV", "") == "1":
        raise RuntimeError(f"missing required production config: {', '.join(n for n, _ in missing)}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    Handles startup and shutdown events.
    """
    # Startup
    # Again: uvicorn's access logger did not exist at import time.
    _install_log_redaction()
    logger.info("Starting Mira Backend API...")

    # Validate critical config before anything else
    from api.auth import validate_jwt_config

    validate_jwt_config()
    _report_missing_env()

    # Run database migrations if needed
    try:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()

        # Run migration scripts from migrations directory
        migrations_dir = Path(__file__).parent.parent / "migrations"
        if migrations_dir.exists():
            # List of migrations to run in order.
            #
            # Two entries here have no .sql on disk (002_add_ai_quality_tracking,
            # 024_add_image_urls). That is deliberate, not rot: both were applied to every
            # environment long ago and their files were later removed. The
            # `migration_path.exists()` guard below skips them. The reasons live in
            # tests/test_migration_registry.py::KNOWN_ABSENT, which also fails the build if a
            # .sql lands in migrations/ without being registered here — the guard that would
            # have caught 003_pinterest_taste_profile sitting unregistered for months.
            #
            # This is the ONLY migrations directory the app reads. Do not add a second one.
            migration_files = [
                "001_add_style_profile.sql",
                "002_add_ai_quality_tracking.sql",
                "003_add_outfit_items_layer_role.sql",
                # Two 003_* files exist and only the one above was ever registered, so
                # the Pinterest schema below never ran through this runner. It is on
                # prod because someone applied it by hand; a FRESH database got no
                # pinterest_connections / pinterest_board_scans / style_signals at all,
                # while api/routes/pinterest.py and api/models.py read and write all
                # three. schema.sql does not create them either.
                # Both are idempotent (CREATE TABLE / CREATE INDEX / ADD COLUMN
                # IF NOT EXISTS), so listing them is a no-op on any database that
                # already has them. 003 creates the tables and 004 alters one of
                # them, so this order matters.
                # tests/test_migration_registry.py now fails if a migration file on
                # disk goes unregistered again — the number collision is what let this
                # sit unnoticed, and it would have recurred.
                "003_pinterest_taste_profile.sql",
                "004_mira_board.sql",
                "005_add_compatibility_graph.sql",
                "006_compatibility_graph_constraints.sql",
                "007_add_lifecycle_state.sql",
                "008_add_waitlist.sql",
                "009_outfit_items_fk_restrict.sql",
                "009_add_user_style_dna.sql",
                "010_add_outfit_outcomes.sql",
                "011_fix_outfit_feedback_schema.sql",
                "012_add_favorite_brands.sql",
                "013_add_user_memories.sql",
                "014_add_rate_limit_buckets.sql",
                "015_add_daily_snaps.sql",
                "016_add_outfit_detail_image.sql",
                "017_add_vector_hnsw_indexes.sql",
                "018_outfit_items_fk_cascade.sql",
                "019_add_closet_item_tags.sql",
                "020_expand_outfit_action_check.sql",
                "021_add_closet_composite_indexes.sql",
                "022_add_dislikes_constraints.sql",
                "023_add_rejection_reason.sql",
                "024_add_image_urls.sql",
                "025_add_style_dna_missing_columns.sql",
                "026_add_social_auth_columns.sql",
                "027_conversational_entries.sql",
                "028_raw_session_logs.sql",
                "029_distilled_sessions.sql",
                "030_style_dna_columns.sql",
                "031_enriched_memory.sql",
                "032_taste_identity.sql",
                "033_add_product_library.sql",
                "034_add_inspo_outfits.sql",
                "035_add_inspo_outfit_swipes.sql",
                "036_add_inspo_item_taps.sql",
                "037_add_product_library_caching_columns.sql",
                "038_extend_inspo_source.sql",
                "039_add_product_library_attributes.sql",
                "040_add_product_library_display_image.sql",
                "041_add_inspo_collage_cache.sql",
                "042_add_closet_seen_source_columns.sql",
                "043_add_users_mart_state.sql",
                "044_drop_inspo_tables.sql",
                "045_drop_orphaned_columns.sql",
                # Convergence cleanup drop-migrations. Applied out-of-band to prod
                # ahead of being listed here; all are idempotent (IF EXISTS), so the
                # runner records them as applied (or no-ops) on any DB — and a fresh
                # DB now drops the retired columns/tables instead of stranding them
                # (e.g. 049 drops conversational_entries, created back in 027).
                "046_drop_avatar_turncount.sql",
                "047_drop_scheduler_tables.sql",
                "048_drop_user_favorite_brands.sql",
                "049_drop_conversational_entries.sql",
                "050_sandbox_state.sql",
                # 051 drops the dead mart_events columns; its .sql file lands in the
                # Batch B PR. Listing it here is safe before that merges — the runner
                # skips any migration whose file is absent (see migration_path.exists()).
                "051_drop_mart_events_dead_columns.sql",
                # Taste identity evolution v1 (#108 step 6): the cadence-review
                # clock. Additive one-column ALTER (IF NOT EXISTS), idempotent.
                "052_add_users_last_identity_review_at.sql",
                # Per-turn record carrier (board #127). Two additive
                # CREATE TABLE IF NOT EXISTS + their indexes; idempotent,
                # no data movement, no dependency on an earlier migration.
                "053_add_turn_records.sql",
                # Shopify Local Product Index (board #1): new local_products catalog the
                # feed mixes into the per-need candidate pool. Additive, gated off in prod
                # by SHOPIFY_LOCAL_INDEX_ENABLED until validated. Renumbered 052->054 on
                # rebase (main landed 052/053 first).
                "054_add_local_products.sql",
                # Reasoning Multiplexer v1 (board #348): persistence for the VerdictArtifact.
                # DDL only — offline instrument, no live route reads/writes this on the
                # coaching path. "The persistence is the instrument" (#346).
                "055_add_verdict_artifacts.sql",
                # Board #435 §3: execution_score is deleted from the reasoner (R1 took it off
                # the disposition, R3 deleted the field) — drop the now-dead lifted column.
                # Historical rows keep the value inside the `artifact` JSONB.
                "056_drop_verdict_execution_score.sql",
                # Board #584/#586: production has never written a verdict artifact — store_artifact
                # had two callers, both offline. These are the columns the rows need before we
                # start keeping them: user_id (the fit_block is per-user, and the FK cascade IS
                # the account-deletion purge Marcus made the retention ruling conditional on) and
                # frame_hash (which photo, without storing the photo).
                "057_verdict_artifacts_user_and_frame.sql",
                # Board #588: adopted must be NULLABLE and written NULL until merge 2 sets it.
                # Nothing has ever written True, so NOT NULL DEFAULT FALSE made every row assert
                # "this read was never voiced" — false on most of them, since the fork is primary.
                # A wrong default is worse than a missing value because it will be believed.
                "058_verdict_artifacts_adopted_nullable.sql",
                # Board #616/#618: adopted -> read_narrated, and it finally gets a wirer.
                # Merge 2's seam was going to set it; #610 ruled that seam out, so 058 left a
                # column whose comment pointed at a seam that will not exist. TRUE = spoken as
                # the rating, FALSE = a turn tried and it did not land, NULL = nobody asked.
                "059_verdict_artifacts_read_narrated.sql",
                # Voice-first onboarding accumulator (board #137/#138). Two additive
                # CREATE TABLE IF NOT EXISTS + indexes; idempotent, touches no existing
                # table. Renumbered 054->060 on rebase — main landed its own 054 while
                # this branch sat, and a number collision is exactly what let an
                # unregistered migration hide for months (see the 003_* note above).
                "060_add_onboarding_accumulator.sql",
                # She always speaks; the user answers by voice OR text. One additive
                # nullable column recording which, so typed answers can't hide inside
                # runs labelled `onboarding_voice`.
                "061_add_onboarding_input_mode.sql",
                "062_add_closet_predication_axes.sql",
                # The first Mart drop must be tied to the onboarding inputs that produced it.
                # This monotonic counter makes a late style write detectable server-side.
                "063_add_mart_profile_version.sql",
                "064_add_apple_refresh_token.sql",
                "065_add_weather_location.sql",
                "066_add_weather_location_label.sql",
                # Daily Mart release lifecycle: one queued candidate, revision-guarded
                # promotion, and edition-level analytics attribution.
                "067_daily_mart_refresh.sql",
                "068_voice_tickets.sql",
                # H4 (audit): chat identifiers we need to purge from Hume at account-deletion
                # time. See migration file for the retention rationale. Renumbered 068->069
                # on rebase — main landed 068_voice_tickets first.
                "069_add_users_hume_chat_ids.sql",
                # Tester feedback capture (board #221/#223). One table, Settings is the
                # only writer today; session attachment is resolved server-side.
                "070_add_user_feedback.sql",
                # The durable record that a session EXISTED, so W4 retention becomes
                # computable. Written from the TURN path, not session end — a Railway
                # redeploy takes the end write with it and text has no session end at all.
                "071_session_activity.sql",
                # Per-session quality counters on the 071 row. No new write: they are held
                # on SessionState and flushed by the upsert 071 already does each turn.
                "072_session_quality_columns.sql",
                # Onboarding funnel, first-write-wins. Server-owned: every writer is an
                # existing backend chokepoint, so nothing here is client-asserted.
                "073_user_milestones.sql",
                # PMF survey (Sean Ellis), once per user. Eligibility is computed at read
                # time from session_activity + users.created_at, never stored.
                "074_pmf_survey.sql",
                # Outfit visual retrieval: structured local-product attributes and a
                # separately-provenanced cache for bounded Shopify Catalog fill.
                "075_enrich_local_products_for_outfits.sql",
                # Web mart intake (eura.style/make): submissions, marts, references,
                # review items and events for the founder-curated 48h demand test.
                "076_mart_intake.sql",
                # Intake photos stored in Postgres (prod has no S3 configured).
                "077_mart_reference_images_in_db.sql",
                # "Connect Pinterest" on /make: anonymous 24h links + board data on references.
                "078_mart_pinterest_links.sql",
                "079_mart_customer_feedback.sql",
                "080_mart_engagement.sql",
            ]

            with db.get_connection() as conn:
                cursor = conn.cursor()

                # Create migrations tracking table if it doesn't exist
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        id SERIAL PRIMARY KEY,
                        migration_name VARCHAR(255) UNIQUE NOT NULL,
                        applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)

                for migration_file in migration_files:
                    # Check if migration has already been applied
                    cursor.execute("SELECT 1 FROM schema_migrations WHERE migration_name = %s", (migration_file,))
                    if cursor.fetchone():
                        logger.info(f"Migration {migration_file} already applied, skipping")
                        continue

                    # Run the migration
                    migration_path = migrations_dir / migration_file
                    if migration_path.exists():
                        logger.info(f"Running migration: {migration_file}")
                        with open(migration_path) as f:
                            cursor.execute(f.read())

                        # Record that migration was applied
                        cursor.execute(
                            "INSERT INTO schema_migrations (migration_name) VALUES (%s) ON CONFLICT (migration_name) DO NOTHING",
                            (migration_file,),
                        )
                        logger.info(f"Migration {migration_file} applied successfully")

                conn.commit()
                logger.info("All database migrations applied successfully")
    except Exception as e:
        if os.getenv("ENVIRONMENT", "").lower() == "production":
            logger.error(f"Migration failed in production: {e}")
            raise
        logger.warning(f"Could not run migrations: {e}")

    # Start background schedulers (disabled on Railway to avoid duplicate jobs with EC2)
    if os.getenv("DISABLE_SCHEDULERS", "").lower() != "true":
        try:
            from services.wear_signal_scheduler import start_wear_signal_scheduler

            wear_scheduler = start_wear_signal_scheduler(db, run_at_hour=4)
            logger.info("Wear signal scheduler started (runs weekly on Sundays at 4 AM)")
        except Exception as e:
            logger.warning(f"Could not start wear signal scheduler: {e}")
    else:
        logger.info("Background schedulers disabled (DISABLE_SCHEDULERS=true)")

    # Warmup ML models to avoid cold-start latency on first request
    try:
        logger.info("Warming up FashionCLIP model...")
        from services.computer_vision.fashion_clip import load_fashionclip_model

        load_fashionclip_model()
        logger.info("FashionCLIP model warmed up")
    except Exception as e:
        logger.warning(f"FashionCLIP warmup failed (non-fatal): {e}")

    try:
        logger.info("Warming up FASHN segmentor...")
        from services.computer_vision.clothing_segmentor_fashn import FashnSegmentor

        FashnSegmentor()
        logger.info("FASHN segmentor warmed up")
    except Exception as e:
        logger.warning(f"FASHN warmup failed (non-fatal): {e}")

    # Pre-load FashionCLIP so the first request that needs an embedding
    # (mart cache pipeline, candidate assembly anchor) doesn't eat a
    # ~10s cold start. A trivial text embedding forces the lazy singleton.
    try:
        logger.info("Warming up FashionCLIP...")
        from services.computer_vision.fashion_clip import generate_text_embedding

        generate_text_embedding("warmup")
        logger.info("FashionCLIP warmed up")
    except Exception as e:
        logger.warning(f"FashionCLIP warmup failed (non-fatal): {e}")

    # Pre-load rembg model for product image background removal. Loading the
    # u2net model costs ~2s and ~170MB on first use — warming avoids the hit
    # on the first Mart cache pipeline run.
    try:
        logger.info("Warming up rembg for product polish...")
        from services.product_library.polish import warmup as rembg_warmup

        if rembg_warmup():
            logger.info("rembg warmed up")
        else:
            logger.warning("rembg warmup returned False (non-fatal)")
    except Exception as e:
        logger.warning(f"rembg warmup failed (non-fatal): {e}")

    logger.info("Mira Backend API started successfully")

    # Shared voice warmup runs after the server begins accepting connections.
    # The reusable service also owns the optional 45-minute keepalive so startup
    # and refresh cannot drift into different prompt splits.
    import asyncio
    from services.voice.warmkeeper import start_keepalive, warm_controller_import, warm_shared_voice_paths

    if os.getenv("DISABLE_LLM_WARMUP", "").strip().lower() in {"1", "true"}:
        logger.info("LLM warm-up disabled (DISABLE_LLM_WARMUP)")
        asyncio.create_task(warm_controller_import())
    else:
        asyncio.create_task(warm_shared_voice_paths())
        start_keepalive()

    yield

    # Shutdown
    logger.info("Shutting down Mira Backend API...")

    try:
        from services.voice.preparation import registry as voice_preparation_registry
        from services.voice.warmkeeper import stop_keepalive

        await stop_keepalive()
        await voice_preparation_registry.cancel_all()
    except Exception as e:
        logger.warning(f"Could not stop voice warm services: {e}")

    # Stop schedulers first (they may hold DB connections)
    try:
        from services.wear_signal_scheduler import stop_wear_signal_scheduler

        stop_wear_signal_scheduler()
        logger.info("Wear signal scheduler stopped")
    except Exception as e:
        logger.warning(f"Could not stop wear signal scheduler: {e}")

    # Close singleton LLM clients (release httpx connection pools)
    try:
        from controller.intent_classifier import _close_intent_client

        _close_intent_client()
        from controller.response_combiner import _close_combiner_client

        _close_combiner_client()
        logger.info("Singleton LLM clients closed")
    except Exception as e:
        logger.warning(f"Could not close singleton LLM clients: {e}")

    # Close database connection pool last
    try:
        from services.storage.closet_db import close_pool

        close_pool()
    except Exception as e:
        logger.warning(f"Could not close database pool: {e}")


# Create FastAPI application
# Disable API docs in production (set ENVIRONMENT=production)
_is_production = os.getenv("ENVIRONMENT", "").lower() == "production"
app = FastAPI(
    title="Mira Backend API",
    description="AI Fashion Assistant API - Provides endpoints for closet management, outfit generation, and AI-powered style conversations.",
    version="1.0.0",
    docs_url=None if _is_production else "/docs",
    redoc_url=None if _is_production else "/redoc",
    openapi_url=None if _is_production else "/openapi.json",
    lifespan=lifespan,
)

# Configure CORS
ALLOWED_ORIGINS_RAW = os.getenv("ALLOWED_ORIGINS", "")
_dev_origin_regex = None
if not ALLOWED_ORIGINS_RAW or ALLOWED_ORIGINS_RAW.strip() == "*":
    if _is_production:
        logger.warning(
            "ALLOWED_ORIGINS is not set in production! "
            "Defaulting to empty list (no origins allowed). "
            "Set ALLOWED_ORIGINS to your frontend domain(s)."
        )
        ALLOWED_ORIGINS = []
    else:
        ALLOWED_ORIGINS = []
        _dev_origin_regex = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
        logger.info("ALLOWED_ORIGINS not set — using dev regex for localhost")
else:
    ALLOWED_ORIGINS = [origin.strip() for origin in ALLOWED_ORIGINS_RAW.split(",") if origin.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=_dev_origin_regex,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    # X-Mart-Token: eura.style/m/ sends a delivered mart's magic-link token (GET /marts/{id}).
    # X-Pinterest-State: eura.style/make's anonymous Pinterest link (/marts/pinterest/*).
    allow_headers=["Authorization", "Content-Type", "X-Mart-Token", "X-Pinterest-State"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset", "X-Error-Code"],
)


@app.middleware("http")
async def add_rate_limit_headers(request: Request, call_next: Callable) -> Response:
    """Add rate limit headers to responses."""
    response = await call_next(request)

    # Default rate limit headers (actual values set by endpoints)
    if "X-RateLimit-Limit" not in response.headers:
        response.headers["X-RateLimit-Limit"] = "100"
    if "X-RateLimit-Remaining" not in response.headers:
        response.headers["X-RateLimit-Remaining"] = "99"

    return response


@app.middleware("http")
async def log_requests(request: Request, call_next: Callable) -> Response:
    """Log all incoming requests."""
    logger.info(f"{request.method} {request.url.path}")
    response = await call_next(request)
    logger.info(f"{request.method} {request.url.path} - {response.status_code}")
    return response


# Custom exception handler
@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Custom HTTP exception handler with consistent error format."""
    error_code = None
    if exc.headers and "X-Error-Code" in exc.headers:
        error_code = exc.headers["X-Error-Code"]

    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "error": exc.detail, "code": error_code},
        headers={k: v for k, v in (exc.headers or {}).items() if k != "X-Error-Code"},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return request-validation failures in the app's own envelope.

    FastAPI's built-in handler answers `{"detail": [ {...}, ... ]}` — an ARRAY,
    and the one response in the app that did not match the documented
    `{success, data, error}` contract. The iOS client reads
    `data?.detail || data?.error`, so the array won first and reached
    `new ApiError(array)`, which stringifies to "[object Object]". A user who
    typed a short password was told, literally, "[object Object]".

    Scope note: registered app-wide, so it changes the 422 body for every route.
    That is the point — a 422 was the only response still off-contract. The Hume
    CLM endpoint is unaffected: `chat_completions` takes a bare `Request` with no
    Pydantic model and no path/query params, parses the body in its own
    try/except, and answers 401/400 itself, so RequestValidationError cannot fire
    on it. See tests/test_password_policy.py::TestClmUnaffected.
    """
    return JSONResponse(
        status_code=422,
        content={
            "success": False,
            "error": format_validation_message(exc.errors()),
            "code": "VALIDATION_ERROR",
        },
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle unexpected exceptions."""
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500, content={"success": False, "error": "An unexpected error occurred", "code": "INTERNAL_ERROR"}
    )


# Include routers
app.include_router(auth_router)
app.include_router(bridge_router)
app.include_router(color_analysis_router)
app.include_router(conversation_router)
app.include_router(feedback_router)
app.include_router(hume_router)
app.include_router(mart_router)
# Before marts_router: a future GET /marts/{id} must not capture /marts/admin.
app.include_router(marts_admin_router)
app.include_router(marts_router)
app.include_router(onboarding_router)
app.include_router(photo_grading_router)
app.include_router(pinterest_router)
app.include_router(pmf_router)
app.include_router(profile_router)
app.include_router(style_signals_router)
app.include_router(tracking_router)
app.include_router(user_router)
app.include_router(visual_qa_router)
app.include_router(voice_router)
app.include_router(waitlist_router)


# Health check endpoint
@app.get("/health", tags=["Health"])
async def health_check(current_user: dict | None = Depends(get_current_user_optional)):
    """
    Health check endpoint.
    Returns server status and basic information including database connectivity.
    """
    db_ok = False
    try:
        from services.storage.closet_db import ClosetDatabase

        db = ClosetDatabase()
        with db.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            db_ok = True
    except Exception:
        pass

    # WHAT IS ACTUALLY DEPLOYED (board #553). After shipping Terra we could not answer "is Railway
    # running it?" from outside: this endpoint reported a hardcoded "1.0.0" and nothing else, and the
    # failure mode is SILENT — if the deployed key cannot reach the model the reasoner raises, the
    # voice path swallows it, and coaching keeps working on the OLD scorer with nobody the wiser.
    try:
        from services.reasoner.config import deployed_models

        reasoner = deployed_models()
    except Exception:  # never let a diagnostic take down the healthcheck Railway polls
        reasoner = {"error": "unavailable"}

    # WHICH RETRIEVAL CONFIG IS ACTUALLY DEPLOYED. Same failure as `reasoner_models` above, one
    # subsystem over. The 2026-08-27 brand-provenance audit measured the mart at 86% brand-graph
    # brands with `EURA_CATALOG_TIER2_UNGATED=on` (the auditor's local .env) and 97% with it off
    # (the code default) — an 8-point swing on the headline number, and nothing outside Railway
    # could say which one production was running. An audit that cannot read its own retrieval
    # config produces a wrong baseline, and then every delta measured against it is wrong too.
    #
    # Flags only, never secrets: these are all booleans/ints/enums that change ROUTING. SERPAPI_KEY
    # and the Catalog credentials are deliberately absent.
    try:
        import utils.config as _cfg

        retrieval = {
            "engine": os.getenv("EURA_RETRIEVAL_ENGINE", "") or "unset",
            "catalog_tier2_ungated": bool(getattr(_cfg, "EURA_CATALOG_TIER2_UNGATED", False)),
            "catalog_min_surviving": int(getattr(_cfg, "EURA_CATALOG_MIN_SURVIVING", 3)),
            "catalog_min_brands": int(getattr(_cfg, "EURA_CATALOG_MIN_BRANDS", 0)),
            "catalog_brand_thinness": bool(getattr(_cfg, "EURA_CATALOG_BRAND_THINNESS", False)),
            "catalog_dual_call": bool(getattr(_cfg, "EURA_CATALOG_DUAL_CALL", False)),
            "catalog_taxonomy_filter": bool(getattr(_cfg, "EURA_CATALOG_TAXONOMY_FILTER", True)),
            "catalog_guard_enabled": bool(getattr(_cfg, "EURA_CATALOG_GUARD_ENABLED", True)),
            "catalog_accessories_serp": bool(getattr(_cfg, "EURA_CATALOG_ACCESSORIES_SERP", True)),
            "mart_storefront_depth": bool(getattr(_cfg, "EURA_MART_STOREFRONT_DEPTH", False)),
            "shop_openweb_primary": bool(getattr(_cfg, "EURA_SHOP_OPENWEB_PRIMARY", False)),
        }
    except Exception:  # never let a diagnostic take down the healthcheck Railway polls
        retrieval = {"error": "unavailable"}

    payload = {
        "status": "healthy" if db_ok else "degraded",
        "version": "1.0.0",
        "service": "mira-backend",
        "database": "connected" if db_ok else "unreachable",
    }

    # THE DIAGNOSTIC HALF IS FOR US, NOT FOR THE INTERNET. Everything below answers "what is
    # actually deployed" — the git SHA, the reasoner's model ids, and the eleven retrieval flags
    # that change routing. All of it is why this block exists (board #553, and the 2026-08-27
    # brand-provenance audit that measured an 8-point swing from one flag), and none of it should
    # be readable by an anonymous caller: the commit alone tells someone exactly which known bugs
    # are live. Any signed-in account still sees the full picture, so the diagnostic keeps working
    # for the two of us without a new secret to rotate — Railway's unauthenticated poller reads
    # `status`/`database` above and is unaffected. Audit finding F6.
    if current_user is not None:
        payload["commit"] = (os.getenv("RAILWAY_GIT_COMMIT_SHA") or os.getenv("GIT_COMMIT_SHA") or "unknown")[:8]
        payload["reasoner_models"] = reasoner
        payload["retrieval"] = retrieval
    if not db_ok:
        return JSONResponse(status_code=503, content=payload)
    return payload


# Root endpoint
@app.get("/", tags=["Root"])
async def root():
    """
    Root endpoint.
    Returns API information.
    """
    return {
        "name": "Mira Backend API",
        "version": "1.0.0",
        "description": "AI Fashion Assistant API",
        "docs": "/docs",
        "health": "/health",
    }


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", "8000"))

    uvicorn.run(
        "api.main:app",
        host=host,
        port=port,
        reload=(os.getenv("ENVIRONMENT", "").lower() != "production"),
        log_level="info",
    )
