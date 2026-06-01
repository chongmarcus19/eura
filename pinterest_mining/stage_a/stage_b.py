#!/usr/bin/env python3
"""Lightweight Stage B — induce candidate rules from the observation corpus.

Deterministic aggregation (the "what recurs"), partitioned by aesthetic. Emits candidate rules
with support + provenance, and detects CONDITIONAL contrasts (a principle that resolves
differently across aesthetics) — the structure that is Eura's edge.

NOT production: exact-match only (no semantic dedup), no model-narrated "why", and the corpus is
SEARCH-sourced so support can't clear the board-independence floor -> every rule is PROVISIONAL.
Purpose: prove the conditional structure falls out of real observations.

Usage:  python stage_b.py        # reads runs/*/observations.jsonl -> candidate_rules.jsonl + report
"""
import json, glob, collections, hashlib, sys

VOL = {"oversized", "baggy", "boxy", "wide"}
RELAXED = {"relaxed"}
STRUCT = {"tailored", "straight", "slim", "fitted", "cropped"}
MIN_SUPPORT = 3

def load_corpus():
    obs = []
    for f in glob.glob("runs/*/observations.jsonl"):
        for line in open(f, encoding="utf-8"):
            obs.append(json.loads(line))
    return obs

def partition_by_aesthetic(obs):
    p = collections.defaultdict(list)
    for o in obs:
        for a in o.get("aesthetic_tags", []):
            p[a].append(o)
    return p

def volume_profile(proportion):
    if not proportion or "/" not in proportion:
        return "other"
    top, bot = [s.lower() for s in proportion.split("/", 1)]
    top_voluminous = any(w in top for w in VOL | RELAXED)
    bot_structured = any(w in bot for w in STRUCT)
    bot_voluminous = any(w in bot for w in VOL | RELAXED)
    if bot_structured and not (any(w in bot for w in VOL)):
        return "balanced (volume up top, structured bottom)"
    if top_voluminous and bot_voluminous:
        return "double-volume (voluminous top AND bottom)"
    return "other"

def footwear_class(fs):
    if not fs:
        return None
    s = fs.lower()
    if "sock" in s and any(w in s for w in ("sneaker", "samba", "jordan", "clog", "new balance")):
        return "chunky/retro sneakers + visible white crew socks"
    if "loafer" in s:
        return "leather loafers"
    if "sandal" in s:
        return "leather sandals"
    if "boot" in s:
        return "leather boots"
    if "sneaker" in s:
        return "clean low sneakers"
    return s

def dominant(items):
    c = collections.Counter(x for x in items if x and x != "other")
    return c.most_common(1)[0] if c else (None, 0)

def rid(*parts):
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:10]

def make_rule(principle, heuristic, aesthetic, support_obs, conf):
    return {
        "rule_id": rid(principle, aesthetic, heuristic),
        "heuristic": heuristic,
        "principle": principle,
        "conditions": {"aesthetic": [aesthetic],
                       "occasion": sorted({o for ob in support_obs for o in ob.get("occasion_signals", [])})},
        "support_count": len(support_obs),
        "board_count": None,                 # SEARCH-sourced: board-independence floor NOT met
        "sources": sorted({ob["source"]["item_id"] for ob in support_obs}),
        "confidence": conf,
        "status": "candidate",
        "provisional": True,                 # search-sourced -> cannot earn a rule per spec §5
        "created_by": "stage_b_lite",
    }

def main():
    obs = load_corpus()
    parts = partition_by_aesthetic(obs)
    print(f"corpus: {len(obs)} observations across {len(parts)} aesthetic partitions\n")
    rules = []
    profile_by_aesthetic = {}

    for aes, group in sorted(parts.items(), key=lambda kv: -len(kv[1])):
        if len(group) < MIN_SUPPORT:
            continue
        # --- proportion / volume principle ---
        profiles = [volume_profile(o.get("proportion", "")) for o in group]
        prof, n = dominant(profiles)
        profile_by_aesthetic[aes] = (prof, n, len(group))
        if prof and n >= MIN_SUPPORT:
            supp = [o for o in group if volume_profile(o.get("proportion", "")) == prof]
            conf = "med" if n >= 5 else "low"
            rules.append(make_rule("volume_balance", f"In {aes}, {prof}", aes, supp, conf))
        # --- footwear principle ---
        feet = [footwear_class(o.get("footwear_summary")) for o in group]
        fc, fn = dominant(feet)
        if fc and fn >= MIN_SUPPORT:
            supp = [o for o in group if footwear_class(o.get("footwear_summary")) == fc]
            rules.append(make_rule("footwear", f"In {aes}, finish with {fc}", aes, supp, "low" if fn < 5 else "med"))

    # --- conditional contrast detection (the edge) ---
    print("=== CONDITIONAL CONTRASTS (a principle resolving differently by aesthetic) ===")
    vb = {a: p for a, (p, n, t) in profile_by_aesthetic.items() if p}
    distinct = set(vb.values())
    if len(distinct) > 1:
        print("  volume_balance is CONDITIONAL:")
        for a, p in sorted(vb.items(), key=lambda kv: kv[0]):
            n, t = profile_by_aesthetic[a][1], profile_by_aesthetic[a][2]
            print(f"     {a:16s} -> {p}   ({n}/{t})")
        print("  => store as separate conditional rules, NOT one winner (spec §6).")
    else:
        print("  (no contrast yet — need >1 well-populated aesthetic)")

    with open("candidate_rules.jsonl", "w", encoding="utf-8") as fh:
        for r in rules:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"\n=== {len(rules)} CANDIDATE RULES (all provisional — search-sourced) ===")
    for r in sorted(rules, key=lambda r: (r["principle"], -r["support_count"])):
        cond = ",".join(r["conditions"]["aesthetic"])
        print(f"  [{r['principle']:14s} | {cond:16s} | supp {r['support_count']:2d} | {r['confidence']}]  {r['heuristic']}")
    print("\nwrote candidate_rules.jsonl")

if __name__ == "__main__":
    main()
