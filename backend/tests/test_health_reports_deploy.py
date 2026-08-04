"""Board #553: /health has to answer "what is actually deployed?"

After Terra shipped we could not tell from outside whether Railway was running it. That matters
because the failure is SILENT — if the deployed key cannot reach the model the reasoner raises, the
voice path swallows it, and coaching carries on against the OLD scorer with nobody the wiser.

These pin the DIAGNOSTIC's shape, not the model identities — those live in
test_verdict_model_override.py, where changing them is a deliberate edit against the bake-off that
justified it. The tests import services.reasoner.config rather than api.main on purpose: importing
the app loads CLIP and the DB pool, which is why nothing else in tests/ imports it.
"""

from __future__ import annotations

from services.reasoner.config import (
    FIT_MODEL,
    PERCEPTION_MODEL,
    SITUATION_MODEL,
    VERDICT_MODEL,
    deployed_models,
)


def test_reports_all_four_layers():
    """The whole point: curl the deploy and see which models it will actually use."""
    assert deployed_models() == {
        "observation": PERCEPTION_MODEL,
        "read": VERDICT_MODEL,
        "room": SITUATION_MODEL,
        "taste": FIT_MODEL,
    }


def test_tracks_config_rather_than_restating_it():
    """A hand-copied dict would drift the moment someone flips a model — the exact bug class this
    endpoint exists to catch. Rebinding the constant must move the reported value with it."""
    import services.reasoner.config as cfg

    original = cfg.VERDICT_MODEL
    try:
        cfg.VERDICT_MODEL = "sentinel-model"
        assert deployed_models()["read"] == "sentinel-model"
    finally:
        cfg.VERDICT_MODEL = original


def test_leaks_no_secrets():
    """/health is UNAUTHENTICATED. Model names are the disclosure Marcus signed off on; a key is
    not, and a future edit here must not quietly widen that."""
    blob = " ".join(deployed_models().values()).lower()
    for smell in ("sk-", "key", "token", "secret", "postgres://", "password"):
        assert smell not in blob
