"""Offline before/after: which sections render, and where they land.

Free half of the plan's §5. Catches "a rule stopped firing" outright and QUANTIFIES
"a rule changed recency weight", which is the half only the live sweep can judge.
"""

import sys, itertools

sys.path.insert(0, "backend")
from prompts import eura_coaching_system as m

SEP = "\n\n---\n\n"


def old_order(ctx):
    names = list(m._CORE_SECTIONS)
    for n, g in m._CONDITIONAL_SECTIONS.items():
        if g(ctx):
            names.append(n)
    return [n for n in names if n in m._PROMPT_SECTIONS]


def new_order(ctx):
    names = list(m._CORE_SECTIONS)
    for n, g in m._CONDITIONAL_STABLE.items():
        if g(ctx):
            names.append(n)
    names += [n for n, g in m._CONDITIONAL_VOLATILE.items() if g(ctx)]
    return [n for n in names if n in m._PROMPT_SECTIONS]


def positions(names):
    """char offset of the START of each section, as rendered."""
    out, cur = {}, 0
    for n in names:
        out[n] = cur
        cur += len(m._PROMPT_SECTIONS[n]) + len(SEP)
    return out, cur


BASE = dict(
    transcript="what should i wear",
    modality="voice",
    camera_available=True,
    current_state="idle",
    occasion="client dinner thursday",
)

SCENARIOS = {
    "T1 opening": {},
    "T2 coaching": dict(current_state="coaching_active"),
    "T3 items on table": dict(
        current_state="coaching_active",
        item_state={
            "items": [{"name": "navy blazer"}],
            "accepted": ["navy blazer", "white oxford", "brown loafers"],
        },
    ),
    "T4 teach-me": dict(current_state="coaching_active", intent="fashion_question"),
    "T5 restated": dict(current_state="coaching_active", outfit_already_stated=True),
    "T6 locked": dict(current_state="coaching_active", outfit_locked=True),
    "T7 closed": dict(user_closed=True),
    "camera open": dict(camera_active=True, camera_open=True),
    "camera declined": dict(camera_declined=True),
    "funeral floor": dict(
        occasion="a funeral service", item_state={"accepted": ["cargos", "bomber"]}
    ),
    "backchannel": dict(filler_turn=True),
    "purchase question": dict(purchase_question=True),
    "multi occasion": dict(occasions=[{"name": "wedding"}, {"name": "client dinner"}]),
}

any_drop = False
rows = []
for label, ov in SCENARIOS.items():
    ctx = {**BASE, **ov}
    o, n = old_order(ctx), new_order(ctx)
    if set(o) != set(n):
        any_drop = True
        print(
            f"!! {label}: SECTION SET CHANGED  missing={set(o) - set(n)} added={set(n) - set(o)}"
        )
    po, to = positions(o)
    pn, tn = positions(n)
    assert to == tn, (to, tn)
    moved = {s: pn[s] - po[s] for s in o if pn[s] != po[s]}
    later = {s: d for s, d in moved.items() if d > 0}
    earlier = {s: d for s, d in moved.items() if d < 0}
    rows.append(
        (
            label,
            len(o),
            len(moved),
            len(later),
            len(earlier),
            max(later.values(), default=0),
            min(earlier.values(), default=0),
        )
    )

print(
    f"{'scenario':<20}{'secs':>5}{'moved':>7}{'later':>7}{'earlier':>9}{'max+':>8}{'max-':>8}"
)
for r in rows:
    print(f"{r[0]:<20}{r[1]:>5}{r[2]:>7}{r[3]:>7}{r[4]:>9}{r[5]:>8}{r[6]:>8}")
print()
print("section set identical in every scenario:", not any_drop)

# Which STABLE sections move earlier, and past what — the one direction the register
# calls unsafe. Reported by name because "how much" is not the question; "which rule"
# is.
ctx = {**BASE, **SCENARIOS["T3 items on table"]}
o, n = old_order(ctx), new_order(ctx)
po, _ = positions(o)
pn, _ = positions(n)
print("\nSTABLE sections that move EARLIER on a typical mid-session turn:")
for s in o:
    if pn[s] < po[s]:
        jumped = [x for x in o if po[x] < po[s] and pn[x] > pn[s]]
        print(
            f"  {s:<32} {pn[s] - po[s]:>+7} chars, now renders before: {', '.join(jumped)}"
        )
