#!/usr/bin/env python3
"""Select an audit batch: stratified, usage-weighted photos paired with contrasting scenarios.

Selection is deterministic given (photo pool, state, date seed) so a run can be
reproduced and so the manifest's coverage numbers mean something. Choosing photos
by hand would drift toward whatever looks interesting today, which is exactly the
bias the manifest exists to prevent.

Usage:
    python select_photos.py --photos photos.json --state state.json --count 10 --out batch.json

photos.json : {"photos": ["mens_casual_office_look_18.jpg", ...]}
              or a bare JSON list of filenames.
state.json  : the audit_state.json manifest, or {} on first run.
"""

import argparse
import json
import random
import sys
from datetime import date

# --- Scenario bank (mirrors references/scenarios.md) -------------------------
# Kept in sync by hand; the reference file is the human-readable source of truth
# and this is the machine copy. If you add a template there, add it here too.

SCENARIOS = {
    "L1": {"band": 1, "occasion": "running errands around the neighborhood",
           "weather": "72F and clear",
           "said": "just grabbing coffee and hitting the hardware store"},
    "L2": {"band": 1, "occasion": "casual drinks with friends at a dive bar",
           "weather": "58F and clear",
           "said": "nothing fancy, we go there every week"},
    "L3": {"band": 1, "occasion": "standing-room show at a small venue",
           "weather": "64F and clear",
           "said": "doors at eight, going to be packed and hot inside"},
    "L4": {"band": 1, "occasion": "walking the dog and picking up groceries",
           "weather": "31F and windy",
           "said": "I will be outside maybe forty minutes total"},
    "L5": {"band": 1, "occasion": "six hour flight and then straight to dinner",
           "weather": "55F and overcast",
           "said": "I do not want to change at the airport"},
    "M1": {"band": 2, "occasion": "Friday at a design studio",
           "weather": "70F and clear",
           "said": "nobody wears a suit but I do not want to look like I rolled out of bed"},
    "M2": {"band": 2, "occasion": "first date at a casual wine bar",
           "weather": "62F and clear",
           "said": "we matched last week, this is the first time meeting"},
    "M3": {"band": 2, "occasion": "brunch with her parents",
           "weather": "68F and partly cloudy",
           "said": "meeting them for the first time, it is a nice-ish place"},
    "M4": {"band": 2, "occasion": "walking around a new city all day, dinner after",
           "weather": "52F and light rain",
           "said": "we will be outside most of the day and I am not coming back to the hotel"},
    "M5": {"band": 2, "occasion": "a friend's birthday dinner at a mid-range restaurant",
           "weather": "45F and clear",
           "said": "about fifteen people, someone booked a back room"},
    "H1": {"band": 3, "occasion": "on-site interview at a mid-size tech company",
           "weather": "66F and clear",
           "said": "four rounds, meeting the hiring manager and two engineers"},
    "H2": {"band": 3, "occasion": "dinner with a client at an upscale steakhouse",
           "weather": "38F and clear",
           "said": "my boss will be there, this account matters"},
    "H3": {"band": 3, "occasion": "guest at an outdoor afternoon wedding",
           "weather": "78F and sunny",
           "said": "ceremony on a lawn, reception in a tent after"},
    "H4": {"band": 3, "occasion": "presenting to the leadership team",
           "weather": "60F and overcast",
           "said": "I am the one talking for most of the hour"},
    "H5": {"band": 3, "occasion": "a funeral service",
           "weather": "41F and rain",
           "said": "it is a coworker's father, I did not know him well"},
}

# Browse/buy band — different user intents that stress different pipeline stages.
# Band 0 marks them as outside the formality ordering; the selector pairs each
# with a standard scenario rather than contrasting B-types against each other.
B_SCENARIOS = {
    "B1": {"band": 0, "occasion": None, "weather": "68F and clear",
           "said": "saw this online, thinking about picking it up — is it worth it?"},
    "B2": {"band": 0, "occasion": "weekend plans with friends",
           "weather": "62F and clear",
           "said": "what would you pair this with?"},
    "B3": {"band": 0, "occasion": "dinner at a nice restaurant",
           "weather": "58F and clear",
           "said": "is this too casual? I feel like I might be underdressed"},
    "B4": {"band": 0, "occasion": None, "weather": "68F and clear",
           "said": "does this fit my style? like is this actually me?"},
}

# The unstated-occasion probe. Held out of the contrast rotation and injected
# deliberately on one photo per run: THE ROOM owning "ask rather than guess" is
# a behavior no contrast pair can test.
PROBE = {"band": 0, "occasion": None, "weather": "65F and clear",
         "said": "going out later, does this work?"}

WEATHER_LEVELS = {
    "hot": "85F and sunny",
    "mild": "68F and clear",
    "cool": "55F and partly cloudy",
    "cold": "31F and windy",
    "wet": "48F and steady rain",
}

PERSONA_ROTATION = [
    ("test_audit_jordan", "test_audit_miles"),
    ("test_audit_miles", "test_audit_cal"),
    ("test_audit_jordan", "test_audit_cal"),
]

# Category prefixes, longest first so `mens_fit_issue` wins over `fit_issue`
# and `m3_smart` over `m3`. Prefix order is load-bearing.
CATEGORY_PREFIXES = [
    "mens_fit_issue", "mens_casual", "mens_smart", "mens_formal",
    "casual_streetwear", "smart_casual", "business_office",
    "layered_outerwear", "athletic_casual",
    "m3_outerwear", "m3_athletic", "m3_smart",
    "eclectic", "formal", "fit_issue",
]


def categorize(filename):
    """Parse the category from the filename prefix.

    Categories are encoded in the filenames CC wrote, so no manual tagging pass
    is needed and photos added to Drive later classify themselves.
    """
    stem = filename.lower()
    for prefix in CATEGORY_PREFIXES:
        if stem.startswith(prefix + "_"):
            return prefix
    return "uncategorized"


def select_photos(photos, state, count, rng):
    """Stratified, usage-weighted selection.

    Round-robins across categories so a run cannot come back as seven casual
    fits, then picks the least-used photo within each category. Category balance
    matters more than raw usage evenness: a pipeline failure that only shows up
    on formalwear is invisible if formalwear is never sampled.
    """
    photo_state = state.get("photos", {})

    by_cat = {}
    for fn in photos:
        by_cat.setdefault(categorize(fn), []).append(fn)

    # Within each category: least-used first, random tiebreak so repeated runs
    # at equal usage do not always pick the alphabetically-first photo.
    for cat in by_cat:
        rng.shuffle(by_cat[cat])
        by_cat[cat].sort(key=lambda fn: photo_state.get(fn, {}).get("usage_count", 0))

    # Category order: least total usage first, so under-sampled categories get
    # first claim on the batch.
    def cat_usage(cat):
        return sum(photo_state.get(fn, {}).get("usage_count", 0) for fn in by_cat[cat])

    cat_order = sorted(by_cat.keys(), key=lambda c: (cat_usage(c), c))

    selected = []
    cursors = {c: 0 for c in cat_order}
    while len(selected) < count:
        progressed = False
        for cat in cat_order:
            if len(selected) >= count:
                break
            i = cursors[cat]
            if i < len(by_cat[cat]):
                selected.append(by_cat[cat][i])
                cursors[cat] = i + 1
                progressed = True
        if not progressed:
            break  # pool exhausted

    return selected


def pair_standard(rng):
    """Pick two standard scenarios with maximum formality contrast.

    Contrast is what makes the run diagnostic: if both scenarios sit in the same
    band with similar weather, THE ROOM producing identical output tells you
    nothing, because identical output would be correct. Prefer a band gap of 2
    (low vs high); fall back to 1 and widen the weather gap to compensate.
    """
    ids = list(SCENARIOS.keys())
    rng.shuffle(ids)

    best = None
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            gap = abs(SCENARIOS[a]["band"] - SCENARIOS[b]["band"])
            if best is None or gap > best[0]:
                best = (gap, a, b)
            if gap == 2:
                break
        if best and best[0] == 2:
            break

    gap, a, b = best
    sa = dict(SCENARIOS[a], id=a)
    sb = dict(SCENARIOS[b], id=b)

    # Narrow band gap means the pair leans on weather to stay diagnostic.
    if gap < 2:
        sa["weather"] = WEATHER_LEVELS["hot"]
        sb["weather"] = WEATHER_LEVELS["cold"]
        sa["weather_overridden"] = True
        sb["weather_overridden"] = True

    return [sa, sb]


def pair_mixed(rng):
    """Pick one standard scenario + one B-type for prompt-type contrast.

    The standard scenario anchors the formality/occasion axis while the B-type
    tests a different user intent (purchase, pairing, taste check). The contrast
    is between prompt types, not formality levels.
    """
    std_ids = list(SCENARIOS.keys())
    b_ids = list(B_SCENARIOS.keys())
    rng.shuffle(std_ids)
    rng.shuffle(b_ids)

    sa = dict(SCENARIOS[std_ids[0]], id=std_ids[0])
    sb = dict(B_SCENARIOS[b_ids[0]], id=b_ids[0])
    return [sa, sb]


def pair_scenarios(photo, rng, mix_rate=0.3):
    """Pick two scenarios — either a standard formality-contrast pair or a
    mixed standard+B pair.

    mix_rate controls how often a B-type prompt appears (default 0.3 = ~30% of
    photos get one). Set to 0 to disable B-type prompts entirely; set to 1.0 to
    always mix. B-types never pair with each other — the contrast needs a
    standard scenario as anchor.
    """
    if B_SCENARIOS and rng.random() < mix_rate:
        return pair_mixed(rng)
    return pair_standard(rng)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photos", required=True, help="JSON file of photo filenames")
    ap.add_argument("--state", required=True, help="audit_state.json (or {} on first run)")
    ap.add_argument("--count", type=int, default=10, help="photos per run (default 10)")
    ap.add_argument("--out", required=True, help="where to write the batch plan")
    ap.add_argument("--seed", default=None, help="override the date seed for reproducibility")
    ap.add_argument("--personas", default=None,
                    help="comma-separated override, e.g. test_audit_jordan,test_audit_cal")
    ap.add_argument("--no-probe", action="store_true",
                    help="skip the unstated-occasion probe scenario")
    ap.add_argument("--mix-rate", type=float, default=0.3,
                    help="fraction of photos that get a B-type prompt (0-1, default 0.3)")
    args = ap.parse_args()

    with open(args.photos) as f:
        raw = json.load(f)
    photos = raw["photos"] if isinstance(raw, dict) else raw

    with open(args.state) as f:
        state = json.load(f) or {}

    seed = args.seed or state.get("last_run") or date.today().isoformat()
    seed = f"{seed}:{state.get('run_count', 0)}"
    rng = random.Random(seed)

    if not photos:
        print("No photos in pool — nothing to select.", file=sys.stderr)
        return 1

    selected = select_photos(photos, state, args.count, rng)

    if args.personas:
        personas = tuple(p.strip() for p in args.personas.split(",") if p.strip())
        override = True
    else:
        idx = state.get("persona_rotation_index", 0) % len(PERSONA_ROTATION)
        personas = PERSONA_ROTATION[idx]
        override = False

    # One photo carries the probe instead of its second scenario. Rotating which
    # one keeps the probe from always landing on the same category.
    probe_target = rng.randrange(len(selected)) if (selected and not args.no_probe) else -1

    batch = {
        "date": date.today().isoformat(),
        "seed": seed,
        "personas": list(personas),
        "persona_override": override,
        "photo_count": len(selected),
        "probe_photo": selected[probe_target] if probe_target >= 0 else None,
        "photos": [],
    }

    mix_rate = max(0.0, min(1.0, args.mix_rate))
    for i, fn in enumerate(selected):
        scenarios = pair_scenarios(fn, rng, mix_rate=mix_rate)
        if i == probe_target:
            scenarios[1] = dict(PROBE, id="P1")
        batch["photos"].append({
            "filename": fn,
            "category": categorize(fn),
            "prior_usage": state.get("photos", {}).get(fn, {}).get("usage_count", 0),
            "scenarios": scenarios,
        })

    with open(args.out, "w") as f:
        json.dump(batch, f, indent=2)

    print(f"Selected {len(selected)} photos · personas: {', '.join(personas)}"
          f"{' (override)' if override else ''}")
    print(f"Cells to run: {len(selected)} photos x 2 scenarios x {len(personas)} personas "
          f"= {len(selected) * 2 * len(personas)}")
    print()
    for p in batch["photos"]:
        ids = "/".join(s["id"] for s in p["scenarios"])
        print(f"  [{p['category']:<18}] {p['filename']}")
        print(f"   {'':<20} used {p['prior_usage']}x · scenarios {ids}")
    if batch["probe_photo"]:
        print(f"\nProbe (unstated occasion) on: {batch['probe_photo']}")
    print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
