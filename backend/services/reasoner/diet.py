"""Information-diet enforcement (§2) — the mechanism, not a label.

#342 ("taste never moves the verdict") is a PROPERTY here, not a convention: taste cannot move
the verdict because taste is not in Phase B's room. This module makes that auditable and
fail-fast. THE ONE FORBIDDEN MERGE IS B INTO C; merging A into B is fine (and is what v1 does).

- FORBIDDEN_VERDICT_INPUTS: what B may never receive.
- build_diet_audit(): constructs the persisted DietAudit and RAISES if taste is in B's room.
- assert_verdict_diet_clean(): the invariant a build-failing unit test asserts on.
"""

from __future__ import annotations

from .schema import DietAudit

# The taste-bearing inputs Phase B (verdict) must NEVER receive. taste_identity is the primary
# one named in the schema; the brand-graph *taste edges* are the other. Any of these appearing in
# verdict_inputs means the diet leaked and the whole guarantee is void.
FORBIDDEN_VERDICT_INPUTS: frozenset[str] = frozenset(
    {
        "taste_identity",
        "brand_graph_taste_edges",
        "brand_graph",
        "taste_directions_user",
        "closet_matches",  # closet is a taste/ownership signal — C-only
    }
)


class DietViolation(RuntimeError):
    """Raised when Phase B's inputs contain a taste-bearing signal (the forbidden merge)."""


def _leaked(verdict_inputs: list[str]) -> set[str]:
    return set(verdict_inputs) & FORBIDDEN_VERDICT_INPUTS


def assert_verdict_diet_clean(verdict_inputs: list[str]) -> None:
    """Fail if any forbidden taste-bearing input reached Phase B. The build-failing invariant."""
    leaked = _leaked(verdict_inputs)
    if leaked:
        raise DietViolation(
            f"taste leaked into the verdict room: {sorted(leaked)} — the one forbidden merge (B<-taste). "
            f"verdict_inputs={verdict_inputs}"
        )


def build_diet_audit(
    perception_inputs: list[str],
    verdict_inputs: list[str],
    fit_inputs: list[str],
) -> DietAudit:
    """Construct the persisted DietAudit and enforce the invariant at the same time.

    taste_in_verdict_room is computed (not asserted-away): it is persisted so the artifact itself
    proves the property held on the specific row. If it is ever true, we raise rather than write a
    poisoned artifact.
    """
    taste_in_verdict_room = bool(_leaked(verdict_inputs))
    audit = DietAudit(
        perception_inputs=list(perception_inputs),
        verdict_inputs=list(verdict_inputs),
        fit_inputs=list(fit_inputs),
        taste_in_verdict_room=taste_in_verdict_room,
    )
    if taste_in_verdict_room:
        assert_verdict_diet_clean(verdict_inputs)  # raises DietViolation
    return audit
