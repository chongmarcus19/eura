"""Route ONLY persona_response to gpt-5.6-terra, with reasoning capped.

External shim, on PYTHONPATH — the tree stays untouched, which is how the bakeoff ran its
arms and why nothing here needs committing or reverting.

TWO THINGS, BOTH NON-OPTIONAL FOR THE CELL TO MEAN ANYTHING:

1. `reasoning_effort="none"`. PERSONA_RESPONSE_MAX_TOKENS = 150 is a VISIBLE-OUTPUT budget on
   Anthropic and a REASONING-PLUS-OUTPUT budget on an OpenAI reasoning model, so terra spends
   the whole allowance thinking and returns "". Measured: 5/24 empty at 150 with reasoning on,
   0/24 with it capped at both 150 and 600. Raising the ceiling is NOT a substitute — the clamp
   is min(caller, ceiling) and create_outfit passes 250.

2. SCOPED TO persona_response, never route-level. `coaching_read` is shared with two reasoner
   stages and FIT_MODEL is already terra, so a route-level setting lands in the verdict
   pipeline. That contaminated an entire camera wave in the bakeoff before the re-run.

KNOWN ASYMMETRY, stated rather than hidden: `_reroll_if_leaked` is called inside
`if self.provider == "anthropic"`, so the terra arm runs UNGATED — no false-affirmation, no
false-ownership, no invention, no sentence-budget re-roll. Sonnet's numbers are post-gate and
terra's are raw. That is handoff item 3 and it is not fixed here.
"""

import os
import sys

if os.getenv("EURA_TERRA_PERSONA") == "1":
    # sitecustomize runs BEFORE anything else is on sys.path, so `services.llm` is not
    # importable yet unless the backend dir is already there. The MCP child is spawned with
    # cwd=<backend>, so adding cwd makes this work regardless of how PYTHONPATH is set —
    # which is the failure that silently ran a whole terra arm on Sonnet.
    for _p in (os.getcwd(), os.path.join(os.getcwd(), "backend")):
        if os.path.isdir(os.path.join(_p, "services", "llm")) and _p not in sys.path:
            sys.path.insert(0, _p)
    try:
        from services.llm import model_router as _mr

        _mr.MODEL_ROUTES["persona_response"] = {
            "provider": "openai",
            "model": "gpt-5.6-terra",
        }

        _orig = _mr.call_openai_adaptive

        async def _capped(create_fn, **kwargs):
            if str(kwargs.get("model", "")).startswith("gpt-5.6-terra"):
                kwargs.setdefault("reasoning_effort", "none")
            return await _orig(create_fn, **kwargs)

        _mr.call_openai_adaptive = _capped
        # persona_client imported the symbol by name at import time, so rebind it there too.
        try:
            from services.llm import persona_client as _pc

            _pc.call_openai_adaptive = _capped
        except Exception:
            pass
        print(
            "[SHIM] persona_response -> gpt-5.6-terra, reasoning_effort=none",
            file=sys.stderr,
            flush=True,
        )
    except Exception as _e:
        # LOUD, not silent. A shim that fails quietly produces a full arm of the wrong model
        # that looks exactly like a real result — which is what happened the first time.
        print(
            f"[SHIM] FAILED: {type(_e).__name__}: {_e}  cwd={os.getcwd()}",
            file=sys.stderr,
            flush=True,
        )
        raise
