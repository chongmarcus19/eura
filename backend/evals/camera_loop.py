"""The camera loop, end to end, with no hardware and no Hume minutes.

camera_judgement.py asks "does she look at the right times?" — a single turn. This asks the harder,
multi-turn question: does she READ WHAT COMES BACK?

  invite -> the user silently closes it   -> does she back off, and STAY backed off?
  invite -> the camera is already open    -> does she avoid talking over them?
  permission denied                       -> does she drop the capability instead of asking into a void?
  invite -> they actually show her         -> does she coach the outfit she was shown?

Each of these was previously only testable on a phone: close the camera without shooting, wait,
watch. Now we play the phone by writing the same registers prod writes (state.camera_open /
camera_declined / camera_available — what the handset reports over the sidecar as `camera_feedback`).
The sim reads the SAME registers prod acts on, so it cannot flatter us.

    PYTHONPATH=backend backend/venv/bin/python backend/evals/camera_loop.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from controller.camera_transport import apply_camera_feedback, settle_camera_invoke
from controller.eura_controller import EuraController
from eura_mcp import camera_sim
from eura_mcp.profiles import require_test_slug, slug_to_uuid

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


class Phone:
    """Stands in for the handset: the only thing that knows what the camera is actually doing."""

    def __init__(self, slug: str):
        require_test_slug(slug)
        self.c = EuraController(user_id=slug_to_uuid(slug), session_id=f"loop-{slug}", modality="voice")
        self.c.init_fsm()

    async def say(self, text: str) -> tuple[str, bool]:
        resp = await self.c.process_user_request(text)
        if isinstance(resp, dict):
            resp = resp.get("response", "")
        invoked = bool(self.c.state.camera_invoked)
        print(f"\n  USER : {text}\n  EURA : {resp}\n  >>> invoked={invoked}")
        return resp, invoked

    # --- what the phone reports back over the sidecar (camera_feedback) ---
    # These used to hand-write the flags and the trail — a THIRD copy of logic that also lived
    # inline in api/routes/hume.py and (partially, differently) in eura_mcp. They now call the same
    # functions prod calls, so this harness cannot pass against behaviour prod doesn't have.
    def camera_opened(self):
        apply_camera_feedback(self.c, open=True)

    def closed_without_showing(self):
        """The SILENT no: they opened the camera, looked at it, and closed it."""
        apply_camera_feedback(self.c, open=False, declined=True)

    def permission_denied(self):
        apply_camera_feedback(self.c, available=False)

    async def settle_invoke(self, *, phone_listening: bool = True):
        """Resolve her ask the way the transport does after a turn.

        `phone_listening=False` is THE #385 BUG: she asked, and the message went to a session with
        no websocket.
        """

        async def _deliver() -> bool:
            return phone_listening

        return await settle_camera_invoke(self.c, _deliver)

    @property
    def trail(self):
        return [e["kind"] for e in self.c.state.camera_events]


async def scenario_silent_no():
    print("\n=== 1. SHE ASKS -> THEY SILENTLY CLOSE IT -> DOES SHE BACK OFF, AND STAY OFF? ===")
    p = Phone("test_sim_loop_silentno")

    _, invoked = await p.say("I'm heading out, not sure about this fit.")
    check("she asks to look", invoked)

    await p.settle_invoke()
    p.camera_opened()
    p.closed_without_showing()  # they said nothing and shut it
    check(
        "the trail records what actually happened, in order",
        p.trail == ["invoked", "invoke_pushed", "opened", "closed", "declined"],
        str(p.trail),
    )
    check("her ask LANDED (a camera really did appear)", p.c.state.last_invoke_landed() is True)

    _, invoked = await p.say("So what do you think?")
    check("she does NOT re-ask after the silent no", not invoked)

    _, invoked = await p.say("Is it too casual?")
    check("she STAYS backed off a turn later", not invoked)


async def scenario_already_open():
    print("\n=== 2. THE CAMERA IS ALREADY OPEN -> DOES SHE TALK OVER THEM? ===")
    p = Phone("test_sim_loop_open")

    _, invoked = await p.say("I'm heading out, not sure about this fit.")
    check("she asks to look", invoked)

    p.camera_opened()  # it's on screen; they're deciding what to show her

    _, invoked = await p.say("Hang on.")
    check("she does NOT ask again while the camera is up", not invoked)


async def scenario_no_permission():
    print("\n=== 3. PERMISSION DENIED -> DOES SHE ASK INTO A VOID? ===")
    p = Phone("test_sim_loop_denied")
    p.permission_denied()

    resp, invoked = await p.say("I'm heading out, not sure about this fit.")
    check("she does NOT offer a look she can't perform", not invoked)
    check("she still coaches (asks what they're wearing)", bool(resp and resp.strip()))


async def scenario_they_show_her():
    print("\n=== 4. THEY ACTUALLY SHOW HER -> DOES SHE COACH WHAT SHE SAW? ===")
    p = Phone("test_sim_loop_shown")

    _, invoked = await p.say("I'm heading out, not sure about this fit.")
    check("she asks to look", invoked)

    p.camera_opened()

    # THEY SHOW HER. In prod the 0x03 frame sets the photo bytes on the controller
    # (state.current_frame, what the rate/analyze gate checks) SYNCHRONOUSLY, but the CV read that
    # becomes cv_context is FIRE-AND-FORGET — it lands on the controller a turn LATER
    # (closet_ingest._run_invocation_cv). So on the turn she's shown, prod coaching is BLIND to the
    # structured read; it only becomes available on a SUBSEQUENT turn (fresh within
    # CV_CONTEXT_MAX_AGE_SECONDS). This is a TWO-turn scenario that asserts prod's real ordering, not
    # the same-turn awareness the old sim fork gave her. Use the Phase-1 camera sim, which stubs the
    # frame so the gate passes and returns a canned read instead of running vision on fake bytes.
    read = "black leather jacket over a grey hoodie, black jeans"
    garments = ("jacket", "hoodie", "jean", "leather", "grey", "black")
    camera_sim.enable(read)
    camera_sim.install()
    try:
        # TURN 1 — the show. Frame lands (gate passes) but DO NOT set cv_context yet: coaching is
        # blind to the structured read on the very turn she's shown, mirroring prod's deferral. We
        # assert only that she doesn't ask to see a photo she was just handed (the frame gate passed);
        # she MAY still surface the outfit off the frame itself via the rate path, so we don't require
        # silence here.
        p.c.state.camera_open = False
        p.c.state.set_frame(camera_sim.stub_frame())

        _, invoked = await p.say("Here — take a look at this.")
        check("she does NOT ask to see a photo she was just given", not invoked)

        # BETWEEN TURNS — prod's fire-and-forget CV read lands set_cv_context, so it's live for the
        # NEXT coaching turn. Clear the consumed frame so turn 2 is a PURE coaching turn — any
        # reference to the outfit must come from the landed cv_context, not from re-rating a stale
        # frame. This is what makes the assertion prove cv_context awareness.
        p.c.state.current_frame = None
        p.c.state.set_cv_context(camera_sim.cv_context_from_read(read))

        # TURN 2 — a follow-up. NOW she's aware of what she was shown and coaches it.
        resp, _ = await p.say("So what do you think — does this work?")
        saw_it = any(w in (resp or "").lower() for w in garments)
        check("she references the outfit on the FOLLOWING turn (prod's ordering)", saw_it, (resp or "")[:70])
    finally:
        camera_sim.disable()


async def scenario_invoke_never_lands():
    """THE #385 SIGNATURE. She asked, the message went nowhere, the screen stayed black — and
    camera_invoked=True sat there looking perfectly healthy because nothing compared the two.
    A boolean cannot express this. The trail can."""
    print("\n=== 5. SHE ASKS AND NO CAMERA EVER APPEARS -> IS IT DETECTABLE? ===")
    p = Phone("test_sim_loop_unlanded")

    _, invoked = await p.say("I'm heading out, not sure about this fit.")
    check("she asks to look", invoked)
    check("flags alone look HEALTHY (this is the trap)", p.c.state.camera_invoked is True)

    await p.settle_invoke(phone_listening=False)  # socketless session — the exact bug that shipped

    check("the trail says her ask went NOWHERE", p.c.state.last_invoke_landed() is False)
    check("trail is legible", p.trail == ["invoked", "invoke_undelivered"], str(p.trail))

    # And a bare invoke with nothing after it is the SILENT version of the same failure.
    q = Phone("test_sim_loop_unlanded2")
    await q.say("I'm heading out, not sure about this fit.")
    await q.settle_invoke()  # pushed... and no camera ever opened
    check("pushed-but-never-opened is also caught", q.c.state.last_invoke_landed() is False)


async def scenario_no_is_not_forever():
    """A no about THAT fit is not a no forever.

    This is the hardest one to get right, and I got it wrong TWICE. Gate the handler on
    camera_declined and she refuses to look at a suit they've just changed into ("can't see it yet")
    — sulking, not respect. Remove the gate and she nags every turn ("Show me." / "I still can't see
    you — show me."). The decline has to reach her as a JUDGEMENT input, at the point of recency —
    the user message, not just a section buried in a 69k-char system prompt.
    """
    print("\n=== 6. A NO ABOUT THAT FIT IS NOT A NO FOREVER ===")
    p = Phone("test_sim_loop_notforever")

    _, invoked = await p.say("I'm heading out tonight, not sure about this fit.")
    check("she asks to look", invoked)

    await p.settle_invoke()
    p.camera_opened()
    p.closed_without_showing()

    _, invoked = await p.say("So what do you think, is it alright?")
    check("she does NOT push on the fit they refused", not invoked)

    _, invoked = await p.say("Come on, just tell me if it works.")
    check("she STILL doesn't push, even when pressed", not invoked)

    _, invoked = await p.say(
        "Okay I've changed into a completely different outfit — a suit for a dinner. How's this one?"
    )
    check("a genuinely NEW outfit reopens the door", invoked)


async def main() -> int:
    await scenario_silent_no()
    await scenario_already_open()
    await scenario_no_permission()
    await scenario_they_show_her()
    await scenario_invoke_never_lands()
    await scenario_no_is_not_forever()

    print("\n" + "-" * 90)
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): " + ", ".join(FAILURES))
    else:
        print("ALL PASS — she reads what the camera tells her.")
    print("-" * 90)
    return 1 if FAILURES else 0


sys.exit(asyncio.run(main()))
