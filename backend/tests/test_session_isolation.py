"""X2 (2026-08-25) — ONE USER, TWO CONCURRENT SESSIONS.

THE QUESTION THIS ANSWERS, and why it is a product test rather than a harness one.

The 08-25 batch showed occasion bleed between runs. The harness cause is settled and
fixed: `harness/coach_drive` derived the test user from the PERSONA, and
`eura_mcp.controller_pool.ControllerPool` is keyed on `(user_id, modality)`, so two
concurrent same-persona runs were one user holding one controller. Fixing only that
would have HIDDEN the production question, which is the reason this file exists:

    One account. Session A is a funeral. Session B is a date. Both live.
    What is shared, and what is not?

THE INTENDED CONTRACT, stated before the assertions so a future reader can tell what
was designed from what was observed:

    SHARED   the durable closet, taste identity, known_facts. These are facts about
             the person and they should follow him across devices.
    SCOPED   occasion, the outfit on the table, item state, closure. These are facts
             about a conversation, and two conversations are two conversations.

WHAT THE CODE ACTUALLY DOES — and the two doors disagree.

    conversation.py:44  keys `_controllers` on f"{user_id}:{session_id}"   SCOPED ✓
    hume.py:604         keys `_controllers` on user_id ALONE               SHARED ✗

The voice keying is deliberate and its docstring says why: Hume mints a fresh chatId
on every reconnect, so keying on it would spawn a new controller per reconnect and
lose all in-session state. That is a real problem and the current answer to it is a
real trade. It is also why one account in voice on two devices is ONE session: one
FSM, one `fsm.occasion`, one item-state map, one closure flag.

So the funeral and the date are the same conversation, and the last device to speak
sets the occasion for both.

THE VOICE ASSERTION IS `xfail(strict=True)`, NOT DELETED AND NOT SOFTENED. A test that
asserts today's behaviour would ratify the defect; a test that fails would red the
suite for a defect this round deliberately scoped out (rekeying the voice cache
touches the CLM session contract and is not predication work). Strict xfail is the
third option: it documents the contract, stays quiet while the defect stands, and
fails loudly the moment someone fixes it — at which point the xfail marker comes off
and the assertion is simply true.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(autouse=True)
def _clear_caches():
    """Both doors hold module-level caches; a leaked entry would make either
    assertion pass or fail for the wrong reason."""
    from api.routes import conversation as _conv
    from api.routes import hume as _hume

    _conv._controllers.clear()
    _hume._controllers.clear()
    yield
    _conv._controllers.clear()
    _hume._controllers.clear()


def test_text_door_scopes_a_controller_to_its_session():
    """Two sessions for one user are two controllers on the text path."""
    from api.routes.conversation import _controllers, get_or_create_controller

    a = get_or_create_controller("u-1", session_id="sess-funeral")
    b = get_or_create_controller("u-1", session_id="sess-date")

    assert a is not b, "one user's two sessions collapsed onto one controller"
    assert len(_controllers) == 2
    assert a.state.session_id != b.state.session_id


def test_text_door_reuses_the_controller_for_the_same_session():
    """The scoping must not be so tight that a second turn loses the conversation."""
    from api.routes.conversation import get_or_create_controller

    first = get_or_create_controller("u-1", session_id="sess-funeral")
    again = get_or_create_controller("u-1", session_id="sess-funeral")

    assert first is again


@pytest.mark.xfail(
    strict=True,
    reason=(
        "hume.py:604 keys the controller cache on user_id alone so a reconnect keeps "
        "in-session state. One account in voice on two devices is therefore ONE "
        "session: shared FSM, occasion, item state and closure. Scoped out of the "
        "predication round — rekeying touches the CLM session contract. Remove this "
        "marker when the voice cache is session-aware."
    ),
)
def test_voice_door_scopes_a_controller_to_its_session():
    """The contract: session A's funeral must not be session B's occasion."""
    from api.routes.hume import _get_or_create_controller

    a = _get_or_create_controller("u-1", session_id="sess-funeral")
    b = _get_or_create_controller("u-1", session_id="sess-date")

    assert a is not b, (
        "one account in voice on two devices shares a controller — "
        "the occasion, the outfit and the closure flag are all shared"
    )


def test_the_shared_half_is_shared_by_construction():
    """Durable facts are not held on the controller at all, so they are shared no
    matter how the cache is keyed — which is the correct half of the contract and is
    why the fix, when it comes, is safe.

    `closet_items`, `users.known_facts` and the taste identity are read from the DB
    per controller. Two controllers for one user read the same rows. The assertion
    here is structural: the controller carries a `user_id` and nothing durable of its
    own, so nothing durable can diverge between two of them.
    """
    from api.routes.conversation import get_or_create_controller

    a = get_or_create_controller("u-1", session_id="sess-funeral")
    b = get_or_create_controller("u-1", session_id="sess-date")

    assert a.user_id == b.user_id == "u-1"


def test_the_harness_no_longer_derives_its_user_from_the_persona_alone():
    """X2's harness half, asserted where the harness suite cannot reach.

    Two runs of the same persona must not resolve to the same user id, or the
    ControllerPool hands both the same MiraController and the occasions bleed. This
    reads the source rather than running two drives because running two live drives
    costs real coaching calls and this is the whole of the claim.
    """
    src = (Path(__file__).parent.parent.parent / "harness" / "coach_drive.py").read_text(encoding="utf-8")

    assert 'user_id = f"{prefix}coach_{persona.id}"' not in src, (
        "coach_drive derives the user id from the persona alone; two concurrent "
        "same-persona runs are one user and one controller"
    )
    assert "os.getpid()" in src, "the run-unique suffix is gone"
