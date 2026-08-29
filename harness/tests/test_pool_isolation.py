"""V1 — one run is one user, so two runs may share a persona.

WHY THIS TEST EXISTS AND WHY IT IS WORTH ITS OWN FILE. The Phase D plan priced ~15 new persona
YAMLs into the validation wave, on the standing belief (board #27) that the controller pool is
keyed on the persona and that seven packs therefore need seven personas. That belief was true
and is no longer: `coach_drive` stamps the user id per run.

R1 requires every Rule-3.1-bearing run on a persona seeding neither `colors.analysis` nor
`identity.body_notes`, and the roster has exactly two — `colour_live` and `no_analysis`. If a
persona could serve only one run, R1 would cap the wave at two live-arm runs and force fifteen
new files. It can serve many, so it does not, and the wave's largest expensive item disappears.

THE PROPERTY IS LOAD-BEARING AND WAS UNPINNED. It is one f-string in `drive()`, guarded by
nothing, with no test — and its own comment records that the previous shape produced occasion
bleed across concurrent runs and invalidated every run that overlapped another. That is the
class of thing this round has watched regress twice. Pinned here.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_DRIVE = (Path(__file__).resolve().parents[1] / "coach_drive.py").read_text()


class TestOneRunIsOneUser:
    def test_the_user_id_carries_a_per_run_discriminator_not_the_persona_alone(self):
        """The id must vary between two runs of the SAME persona. Persona plus stamp plus pid
        does; persona alone does not, and that is the shape that bled."""
        assert (
            'f"{prefix}coach_{persona.id}_{stamp[9:15]}{os.getpid() % 1000:03d}"'
            in _DRIVE
        ), (
            "the per-run user id derivation moved or changed shape — if it no longer varies "
            "per run, the validation wave needs one persona per pack again"
        )

    def test_two_runs_of_one_persona_resolve_to_different_users(self):
        """The property itself, evaluated rather than matched. Two runs launched in different
        seconds, or in the same second from different processes, must not collide."""

        def uid(persona: str, stamp: str, pid: int, prefix: str = "test_") -> str:
            return f"{prefix}coach_{persona}_{stamp[9:15]}{pid % 1000:03d}"

        same_second = {uid("colour_live", "20260828_120000", p) for p in (101, 202)}
        assert len(same_second) == 2, "two processes in one second collided"

        same_process = {
            uid("colour_live", s, 101) for s in ("20260828_120000", "20260828_120701")
        }
        assert len(same_process) == 2, "two runs from one process collided"

    def test_the_pool_is_keyed_on_the_user_not_the_persona(self):
        """The other half. A per-run user id only buys isolation if the pool keys on it."""
        pool_src = (
            Path(__file__).resolve().parents[2]
            / "backend"
            / "eura_mcp"
            / "controller_pool.py"
        ).read_text()
        assert "dict[tuple[str, str], MiraController]" in pool_src
        assert "key = (user_id, modality)" in pool_src

    def test_the_prefix_is_taken_from_the_server_not_hardcoded(self):
        """`USER_PREFIX` is what keeps harness users out of the real namespace. A hardcoded
        prefix here would be a second copy of it, and it would drift."""
        assert 'prefix = getattr(mcp, "USER_PREFIX", "test_")' in _DRIVE


class TestTheLiveArmRosterIsTheConstraintThatRemains:
    """R1 still binds — it is the personas' CONTENT, not their count, that gates the wave."""

    _PERSONAS = Path(__file__).resolve().parents[1] / "personas"

    def _live_arms(self, text: str) -> bool:
        """Both arms live: no seeded `colors.analysis` and no seeded `identity.body_notes`.
        Read off the YAML text rather than the loader, so a persona cannot go dark by way of a
        loader default that this check never sees."""
        stripped = "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )
        return not re.search(r"^\s*analysis:", stripped, re.M) and not re.search(
            r"^\s*body_notes:", stripped, re.M
        )

    def test_at_least_two_personas_leave_both_rule_31_arms_live(self):
        live = [
            p.name
            for p in sorted(self._PERSONAS.glob("*.yaml"))
            if self._live_arms(p.read_text())
        ]
        assert len(live) >= 2, (
            f"only {live} leave both arms live — a wave whose Rule 3.1 rows are all dark "
            "fails its own gate (R1)"
        )

    def test_a_live_arm_persona_can_carry_more_than_one_pack(self):
        """The conclusion, stated as a test so it cannot quietly revert: because the user id is
        per run, one live-arm persona serves as many packs as the wave needs."""
        assert 'f"{prefix}coach_{persona.id}_' in _DRIVE
