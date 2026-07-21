"""Style-quiz -> coaching-vocabulary normalizer + onboarding taste-identity seed.

Two problems this module solves (eura-board #42->#43, Marcus):

  1. THE QUIZ WAS DEAD. `PUT /user/style-profile` wrote its answers
     (preferredStyles / favoriteColors / avoidColors / bodyType / lifestyle)
     into `user_style_dna.style_preferences` under camelCase keys that NO reader
     knows — and it did so as a WHOLESALE REPLACE, a latent clobber of Pinterest
     data on any re-submit. `normalize_quiz_preferences` translates the answers
     into the SAME canonical lanes Pinterest normalizes into
     (`services/pinterest/vocabulary.py`), so the write can go through the
     non-destructive deep-merge (`ClosetDatabase.upsert_taste_extraction`) that
     the mart feed and coaching prompt actually read.

  2. taste_identity WAS NEVER SEEDED FROM ONBOARDING — only coaching
     distillation wrote it, so a not-yet-coached user was taste-blank at the
     look picker (`mart_factory.select_looks_for_taste`), the brand gate, and
     the coaching anchor. `synthesize_onboarding_anchor` builds a
     taste_identity DETERMINISTICALLY (no LLM) from Pinterest `overall_style` +
     the quiz's preferredStyles, at confidence 0.50 — exactly the coaching
     inclusion threshold. Real coaching sessions land 0.65+ and supersede it via
     the confidence-monotonic `upsert_taste_identity`, so the seed self-heals.

Pure + unit-testable: no DB, no I/O. The persistence wiring lives in the callers
(`api/routes/user.py` for the quiz, `services/pinterest/sync.py` for Pinterest).

Mapping (Marcus-approved):
    preferredStyles -> style_preferences.aesthetic_references   (feed + coaching)
    favoriteColors  -> color_preferences.gravitates_toward
    avoidColors     -> color_preferences.avoids + dislikes_constraints.attributes

bodyType / lifestyle are DELIBERATELY not plumbed (Marcus Q3: low-signal;
coaching picks up body/lifestyle into known_facts from conversation).
"""

from __future__ import annotations

from typing import Any

# Confidence for the onboarding taste_identity seed. Chosen to be EXACTLY the
# coaching inclusion threshold (`_CONDITIONAL_SECTIONS["taste_identity"]` in
# `prompts/eura_coaching_system.py` gates on confidence >= 0.5), so the seed is
# rendered immediately, and a real coaching extraction (0.65+) supersedes it via
# the confidence-monotonic `upsert_taste_identity`.
ONBOARDING_SEED_CONFIDENCE = 0.50

# Cap the number of style terms folded into the synthesized anchor sentence so a
# pathological quiz payload can't produce a run-on anchor.
_MAX_ANCHOR_STYLES = 5


def _clean_terms(value: Any) -> list[str]:
    """Coerce a quiz value into a list of non-blank strings, deduped
    case-insensitively (first-seen casing wins). A bare string becomes a
    one-element list; None/empty/non-str members are dropped. Mirrors
    `services/pinterest/vocabulary._clean_terms` so both onboarding producers
    clean identically."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        s = item.strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def normalize_quiz_preferences(
    preferred_styles: Any = None,
    favorite_colors: Any = None,
    avoid_colors: Any = None,
) -> dict[str, Any]:
    """Translate style-quiz answers into a coaching-vocabulary extraction dict
    ready for `ClosetDatabase.upsert_taste_extraction` (deep-merge, append to
    lists — so a re-submit never clobbers accumulated Pinterest/coaching terms).

    Returns {} when nothing survives cleaning; the caller writes nothing then.

    NOTE: `aesthetic_references` only reaches `style_preferences` through
    `upsert_taste_extraction` because that method's deep-merge allowlist now
    includes it (closet_db). The mart feed reads it via `STYLE_TERM_LANES`
    (`services/closet/profile.py`) and the coaching prompt renders it from
    `style_preferences.aesthetic_references` (`prompts/eura_coaching_system.py`).
    """
    styles = _clean_terms(preferred_styles)
    faves = _clean_terms(favorite_colors)
    avoids = _clean_terms(avoid_colors)

    extraction: dict[str, Any] = {}

    if styles:
        extraction["aesthetic_references"] = styles

    color: dict[str, list[str]] = {}
    if faves:
        color["gravitates_toward"] = faves
    if avoids:
        # avoidColors are a NEGATIVE color signal: they belong in color's
        # `avoids` lane (read by the feed's rejections + the avoided-color taste
        # observation), never in gravitates_toward.
        color["avoids"] = avoids
    if color:
        extraction["color_preferences"] = color

    if avoids:
        # ...and ALSO as dislikes_constraints.attributes, which is the lane the
        # coaching prompt renders as "Attributes to avoid" and the feed reads as
        # a rejection. Two distinct readers, so avoidColors land in both homes.
        extraction["dislikes_constraints"] = {"attributes": avoids}

    return extraction


def _join_terms(terms: list[str]) -> str:
    """Natural-English list join with an Oxford comma: ['a'] -> 'a',
    ['a','b'] -> 'a and b', ['a','b','c'] -> 'a, b, and c'."""
    if not terms:
        return ""
    if len(terms) == 1:
        return terms[0]
    if len(terms) == 2:
        return f"{terms[0]} and {terms[1]}"
    return ", ".join(terms[:-1]) + f", and {terms[-1]}"


def synthesize_onboarding_anchor(
    overall_style: Any = None,
    preferred_styles: Any = None,
) -> dict[str, Any] | None:
    """Build a taste_identity seed payload DETERMINISTICALLY (no LLM) from the
    two explicit onboarding taste signals.

    - Pinterest `overall_style` — the rich GPT-4V phrase ("Japanese minimal with
      relaxed tailoring").
    - quiz `preferredStyles` — the lanes the user picked ("old money",
      "streetwear"); included verbatim so `mart_factory.select_looks_for_taste`'s
      lexical match can lead the right look.

    Returns a payload for `ClosetDatabase.upsert_taste_identity` with a
    `synthesized_anchor` (REQUIRED — the upsert refuses a new identity without
    one) at confidence 0.50, or None when BOTH signals are absent (write nothing,
    unchanged behavior).
    """
    overall = str(overall_style or "").strip()
    styles = _clean_terms(preferred_styles)[:_MAX_ANCHOR_STYLES]

    if not overall and not styles:
        return None

    if overall and styles:
        anchor = f"{overall} — leans {_join_terms(styles)}"
    elif overall:
        anchor = overall
    else:
        anchor = f"Leans {_join_terms(styles)}"

    return {
        "synthesized_anchor": anchor,
        "confidence": ONBOARDING_SEED_CONFIDENCE,
        # set_at_session 0 marks this as the pre-session onboarding seed (real
        # coaching extraction uses sessions 1-3). No user_phrasing yet — the seed
        # is synthesized, not quoted; coaching accumulates verbatim phrasing later.
        "set_at_session": 0,
        "user_phrasing": [],
    }
