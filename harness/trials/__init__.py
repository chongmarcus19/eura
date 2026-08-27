"""A3 and A4 — the two measured trials the camera round is blocked on.

Both are BATCH runs in the shape `pipeline_audit` established: one invocation, detached on
the box, checkpointed after every cell, results to Drive. Neither was triggerable before —
the photo packs existed but nothing ran 80+ or 75+ cells as a single command, which is what
board #11 asked for.

They share `common.py` because they share everything except the grid: seed a persona, send a
photo turn through the real `send_message`, keep what came back, checkpoint, upload. What
differs is which cells they walk and which fields they read off the result.
"""
