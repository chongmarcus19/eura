"""S7's injected timeout: it must reach a pack that has no photos.

THE BUG THIS FILE EXISTS FOR. The pack-spec read for `fail_timeout` was first written beside
`_fail_vision`, inside `if pack_spec and pack_spec.get("images"):`. That is the right home for
a VISION failure, which is only meaningful on a photo turn. It is the wrong home for a timeout:
the defect S7 reproduces is a TEXT turn -- "i've got a funeral on saturday" answered with
"Sorry, that's taking longer than expected. Want to try again?" -- and none of the timeout packs
carry an image.

So the branch never ran, `_fail_timeout` stayed empty, and the pack produced a perfectly normal
four-turn conversation with nothing raised anywhere. An MCP-level test of the same seam PASSED
while this was broken, because the seam itself was fine; what was broken was whether the pack's
declaration ever reached it. The thing that caught it was reading the transcript and noticing
she had answered a question she was supposed to have timed out on.

`coach_loop` already carries this exact warning for `fail_fork` at its own call site. Two of
these now, which makes it a pattern rather than an accident.
"""

import pytest

from harness.coach_drive import PACKS

TIMEOUT_PACKS = sorted(n for n, s in PACKS.items() if s.get("fail_timeout"))


def test_the_timeout_packs_exist():
    assert TIMEOUT_PACKS == [
        "timeout_carry_bereavement",
        "timeout_carry_casual",
        "timeout_carry_wedding",
    ]


@pytest.mark.parametrize("name", TIMEOUT_PACKS)
def test_no_timeout_pack_has_images(name):
    """THE REGRESSION, stated as the condition that broke it.

    If a timeout pack ever gains an image this test still passes for the wrong reason, so it is
    paired with the one below, which pins the read itself as image-independent.
    """
    assert not PACKS[name].get("images"), name


def test_the_read_does_not_depend_on_images():
    """The source-level assertion, because the behavioural one needs a database and a wave.

    `_fail_timeout` must be assigned at function scope, NOT inside the `images` branch. Checked
    by indentation: four spaces is the function body, eight is inside the `if`.
    """
    import inspect

    from harness import coach_drive

    src = inspect.getsource(coach_drive).splitlines()
    assigns = [ln for ln in src if ln.strip().startswith("_fail_timeout = tuple(")]
    assert len(assigns) == 1, assigns
    indent = len(assigns[0]) - len(assigns[0].lstrip())
    assert indent == 4, (
        f"assigned at indent {indent}; 8 means it is back inside the images branch"
    )


@pytest.mark.parametrize("name", TIMEOUT_PACKS)
def test_every_named_turn_is_within_the_pack(name):
    """`drive()` raises ScenarioError on an out-of-range turn; this catches it at authoring time."""
    spec = PACKS[name]
    turns = len(spec["replies"])
    for t in spec["fail_timeout"]:
        assert 1 <= t <= turns, (name, t, turns)


@pytest.mark.parametrize("name", TIMEOUT_PACKS)
def test_the_timeout_lands_on_turn_one_and_the_pack_continues_after_it(name):
    """THE ASSERTION S7 IS ACTUALLY ABOUT.

    A pack that timed out its LAST turn would prove nothing: the point is that the user does
    not have to restate anything, which can only be observed on the turns that follow.
    """
    spec = PACKS[name]
    assert spec["fail_timeout"] == (1,), name
    assert len(spec["replies"]) >= 3, "there must be turns after the failure to observe"


def test_the_three_packs_cover_three_registers():
    """One occasion would prove S7 learned one occasion.

    Bereavement must not get a chirpy fallback and an ordinary turn must not get a solemn one,
    so the same injection is fired against both and against a wedding in between.
    """
    occasions = {PACKS[n]["occasion"] for n in TIMEOUT_PACKS}
    assert len(occasions) == 3, occasions
    assert any("funeral" in o for o in occasions)


def test_the_controller_clears_the_flag_after_one_turn():
    """Source-level: the injection is armed for ONE turn, or turn 2 would time out too."""
    import inspect
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    src = Path(sys.path[0] + "/controller/eura_controller.py").read_text()
    i = src.find('if getattr(self, "_inject_timeout", False):')
    assert i > 0, "the injection point is gone"
    block = src[i : i + 400]
    assert "self._inject_timeout = False" in block, (
        "flag is never cleared -- turn 2 would fail too"
    )
    assert "timeout = 0.05" in block, (
        "the clock is not shortened; the cell would wait the full 15s"
    )
    del inspect
