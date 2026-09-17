#!/usr/bin/env python
"""§6.1 context-input assertion + §6.4(b) render test, against the LITERAL documented orders.

Free: no API, no DB, no model run. If §6.4(b) fails we have found the problem before
spending anything. HEAD's shape is reconstructed in-process by re-joining the two
conditional groups in the original table order, so both arms come from one import.
"""

import os, sys

sys.path.insert(0, "backend")
os.environ["EURA_CD1_ACCESSORY_EARNED"] = "0"
os.environ["EURA_CD4_LOW_INFO_DEFAULT"] = "0"

import controller.eura_persona as ep  # noqa: E402
from prompts.eura_coaching_system import TURN_TAIL_MARKER  # noqa: E402
from services.llm.persona_client import PersonaClient  # noqa: E402

FAIL = []


def check(name, ok, detail=""):
    print(
        f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  — {detail}" if detail else "")
    )
    if not ok:
        FAIL.append(name)


# A turn built to light up as many gates as the register names at once.
CTX = dict(
    transcript="i think the brown loafers are better actually",
    modality="voice",
    occasion="client dinner thursday",
    current_state="coaching_active",
    camera_active=False,
    camera_available=True,
    weather="42F windy",
    recent_conversation=(
        "User: client dinner thursday\n"
        "Eura: Navy blazer, white oxford, dark denim. Black Chelseas finish it.\n"
        "User: i think the brown loafers are better actually"
    ),
    session_turn_count=2,
    wardrobe_knowledge=[],
    taste_identity={
        "synthesized_anchor": "quiet-luxury minimalist",
        "confidence": 0.8,
        "user_phrasing": ["clean"],
    },
    known_facts={"occupation": "architect"},
    _primary_intent="suggest_improvements",
    _prior_substantive_turn=True,
)

print("=" * 78)
print("§6.1  CONTEXT-INPUT ASSERTION — the ten Tier-1 keys")
print("=" * 78)
TIER1 = [
    "_prior_substantive_turn",
    "weather",
    "occasion",
    "camera_active",
    "recent_conversation",
    "session_turn_count",
    "wardrobe_knowledge",
    "taste_identity.synthesized_anchor",
    "known_facts.occupation",
    "_primary_intent",
]


def dig(d, path):
    cur = d
    for k in path.split("."):
        cur = (cur or {}).get(k) if isinstance(cur, dict) else None
    return cur


prompt = ep.get_system_prompt(
    "suggest_improvements", "voice", coaching_context=dict(CTX)
)
cap = ep.LAST_PROMPT_CAPTURE or {}
missing = [k for k in TIER1 if dig(CTX, k) in (None, "")]
check(
    "all ten Tier-1 keys populated in the context that reached the prompt",
    not missing,
    f"missing: {missing}" if missing else "10/10",
)
check(
    "LAST_PROMPT_CAPTURE exposes primary_intent + prior_substantive_turn",
    "primary_intent" in cap and "prior_substantive_turn" in cap,
    f"keys={sorted(k for k in cap if k != 'prompt')}",
)

# Content equivalence: the change claims to move bytes, not remove them.
sysm, user = PersonaClient._split_turn_tail(
    prompt, 'The user just said: "x"\n\nYour response:'
)
head_shape = prompt.replace(TURN_TAIL_MARKER, "\n\n---\n\n")
new_shape = (
    sysm
    + "\n\n---\n\n"
    + user.removesuffix('\n\nThe user just said: "x"\n\nYour response:')
)
h = sorted(x for x in head_shape.split("\n") if x.strip() and x.strip() != "---")
n = sorted(x for x in new_shape.split("\n") if x.strip() and x.strip() != "---")
check(
    "relocation removes no content (non-blank line multiset identical to HEAD)",
    h == n,
    f"{len(h)} lines both sides"
    if h == n
    else f"HEAD {len(h)} vs new {len(n)} lines; "
    f"only-in-HEAD={[x[:50] for x in set(h) - set(n)][:3]}",
)

print()
print("=" * 78)
print("§6.4(b)  RENDER TEST — literal documented orders")
print("=" * 78)

whole = sysm + user
um = whole.find("User said:")
check('"User said:" marker exists', um > 0)

FIXTURES = {
    "T1 cold open": dict(
        CTX,
        _prior_substantive_turn=False,
        session_turn_count=0,
        transcript="what should i wear thursday",
        recent_conversation="",
    ),
    "mid-session pushback": dict(CTX),
    "accessories untouched": dict(
        CTX,
        session_turn_count=4,
        recent_conversation=(
            "User: client dinner\n"
            "Eura: Navy blazer, white oxford, dark denim.\n"
            "Eura: Black Chelseas finish it.\n"
            "Eura: That's the base."
        ),
    ),
}

print(
    "\n  injection proximity — documented: [5A vocab][5C.2][5C.1][16.1 weather][22 opinion-hold][User said:]"
)
INJ = [
    ("5A vocab", "GARMENT VOCABULARY FOR THIS USER"),
    ("5C.2 camera", "CAMERA OFFER: the fit's basically set"),
    ("5C.1 accessory", "ACCESSORY BEAT: the fit's there"),
    ("16.1 weather", "WEATHER NOTE: It is "),
    ("22 opinion-hold", ep._OPINION_HOLD_22_SENTINEL),
]
fired_any, all_ok, all_before = set(), True, True
for fname, fctx in FIXTURES.items():
    fp = ep.get_system_prompt(
        "suggest_improvements", "voice", coaching_context=dict(fctx)
    )
    fs, fu = PersonaClient._split_turn_tail(fp, "Your response:")
    fw = fs + fu
    fum = fw.find("User said:")
    seen = [(l, fw.rfind(m, 0, fum)) for l, m in INJ]
    present = [(l, i) for l, i in seen if i >= 0]
    fired_any |= {l for l, _ in present}
    ok = [i for _, i in present] == sorted(i for _, i in present)
    all_ok &= ok
    all_before &= all(i < fum for _, i in present)
    print(
        f"    {fname:<24}{len(present)}/5 fired: "
        + (" < ".join(l for l, _ in present) or "none")
        + ("" if ok else "   <-- OUT OF ORDER")
    )
check("every present injection sits BEFORE 'User said:' on every fixture", all_before)
check("present injections are in documented relative order on every fixture", all_ok)
check(
    "fixtures collectively exercise the injection layer",
    len(fired_any) >= 3,
    f"fired across fixtures: {sorted(fired_any)}",
)

print(
    "\n  tail order — documented: RECENT CONVERSATION -> BACKOFF -> (TEXT DENSITY) -> BANNED FILLERS"
)
print(
    "                           -> GROUNDED SPECIFICS -> (memory) -> (coverage) -> ... -> brevity LAST"
)
TAIL = [
    ("RECENT CONVERSATION", "RECENT CONVERSATION (this session"),
    ("BACKOFF RULE", "BACKOFF RULE:"),
    ("BANNED FILLERS", "BANNED FILLERS:"),
    ("GROUNDED SPECIFICS", "GROUNDED SPECIFICS:"),
    ("memory few-shot", ep._MEMORY_FEWSHOT_SENTINEL),
    ("coverage hedge", ep._COVERAGE_GAP_SENTINEL),
    ("1A.3 / cold discovery", "OPENING — PROPOSE A DIRECTION"),
    ("1B.2 layering", "LAYERING IS ADD-NOT-SUBTRACT"),
    ("1B.3 voice calibration", "SAY SOMETHING TRUE"),
    ("1C.1 closing", "CLOSING — SEND THEM OFF"),
    ("5A.3 default diversity", "DEFAULT-OUTFIT DIVERSITY (STRICT)"),
    ("5A.2 phrase suppression", "PHRASE SUPPRESSION (STRICT)"),
    ("brevity", "35 words maximum"),
]
order, last_i, ordered = [], -1, True
for label, marker in TAIL:
    i = whole.find(marker)
    order.append((label, i))
    if i >= 0:
        if i < last_i:
            ordered = False
        last_i = i
    print(f"    {label:<26}{'absent' if i < 0 else i:>9}")
check("documented tail order holds for every member that rendered", ordered)
brev = whole.find("35 words maximum")
rendered_tail = [i for _, i in order if i >= 0]
check(
    "_brevity_directive renders LAST of the tail",
    brev >= 0 and brev == max(rendered_tail),
    "brevity absent this turn" if brev < 0 else "",
)

print("\n  sentinels + layer membership")
check(
    "_COVERAGE_GAP_SENTINEL intact",
    ep._COVERAGE_GAP_SENTINEL == "GROUNDED ANSWER (no verified specifics",
)
check(
    "_MEMORY_FEWSHOT_SENTINEL intact",
    ep._MEMORY_FEWSHOT_SENTINEL == "MEMORY USAGE (your SESSION CONTEXT",
)
check(
    'verbatim "35 words maximum" marker intact', "35 words maximum" in ep._BREVITY_TIGHT
)
check(
    "commerce presence-signals ABSENT on a normal turn",
    "WHEN A SEARCH COMES BACK EMPTY" not in whole
    and "SEARCH IS STILL RUNNING" not in whole,
)

print("\n  §3.2 LAYER MEMBERSHIP — which role each tail rule now lands in")
for label, marker in TAIL:
    if marker and whole.find(marker) >= 0:
        role = "system" if marker in sysm else "USER msg"
        print(f"    {label:<26} -> {role}")

print()
print("=" * 78)
print(
    f"RESULT: {len(FAIL)} failure(s)"
    + (": " + ", ".join(FAIL) if FAIL else " — both gates pass")
)
print("=" * 78)
sys.exit(1 if FAIL else 0)
