"""Eura system model generator.

This package produces `docs/system-model/` — a self-contained HTML model of how
Eura's subsystems actually connect. It is a GENERATOR, not a document: the
artifact is regenerated, never hand-edited. A hand-maintained diagram is just a
doc with better graphics, and this repo has proven that docs rot.

Two collectors, because they answer different questions:

  collect_static  — AST + SQL walk over the repo. Who WRITES and who READS every
                    column / function. This is the only way to prove a field is
                    NEVER read; a driven run can only ever show what one run
                    happened to touch.
  collect_driven  — replays a scripted arc through the real controller and
                    captures the per-turn diagnostics dict. Shows what actually
                    flowed, with cost and drop_reason.

The interesting output is where they DISAGREE (see `disagreements` in the
generated model).
"""
