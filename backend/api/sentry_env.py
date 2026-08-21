"""Which Sentry environment this process is reporting as.

WHY THIS IS NOT JUST `os.getenv("SENTRY_ENVIRONMENT", "production")`. It was, and a
laptop run with backend/.env loaded therefore reported INTO the production Sentry
project, LABELLED production. On 2026-08-21 that paged a founder with "MISSING
ANTHROPIC_API_KEY" and "4 of 4 production env vars are missing" — from someone testing
a new startup check locally. Prod was fine: all four are set, and two of them are
fatal-if-absent, so the server could not have booted without them.

An alert channel that cries wolf stops being read, and the one time it is real you skim
past it. The frontend has always got this right — App.tsx derives it from __DEV__ and
sets enabled: !__DEV__ — so this is the backend catching up, not a new idea.

Falls back to ENVIRONMENT rather than demanding a new variable: Railway already sets it
to "production" (it is what verify_clm_auth's fail-closed branch reads), so prod keeps
reporting as production with no deploy change, and anything that has not said otherwise
is development.
"""

import os

DEFAULT_ENVIRONMENT = "development"


def resolve_sentry_environment() -> str:
    """SENTRY_ENVIRONMENT wins, then ENVIRONMENT, else development.

    Blank counts as unset — an env var set to empty string is the shape a bad paste
    takes, and `os.getenv(name, default)` alone would hand back the empty string.
    """
    for name in ("SENTRY_ENVIRONMENT", "ENVIRONMENT"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value.lower()
    return DEFAULT_ENVIRONMENT
