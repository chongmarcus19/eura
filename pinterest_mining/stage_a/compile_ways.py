#!/usr/bin/env python3
"""Compile mined on-body looks into the DISTINCT 'ways' to wear an anchor (the compositional rule).
Groups outfits by their core combo (base-top tonality + bottom + footwear), surfaces each recurring way
as an outfit+logic rule with a count, and reports the dominant tonality (the conditional pattern).
Run: python compile_ways.py runs/lj/lj-black
"""
import json, sys, glob, collections, pathlib

DARK={"black","charcoal","dark grey","dark gray","graphite","dark","jet black","anthracite","navy","dark navy","dark blue","dark brown","espresso"}
LIGHT={"white","cream","ivory","off-white","ecru","beige","tan","sand","light blue","pale blue","light grey","light gray","oatmeal","stone","khaki"}
def cclass(c):
    c=(c or "").lower().strip()
    if any(d in c for d in DARK): return "dark"
    if any(l in c for l in LIGHT): return "light"
    return "mid"
def canon_bottom(t):
    t=(t or "").lower()
    if "jean" in t or "denim" in t and "short" not in t: return "jeans"
    if "trouser" in t or "slack" in t: return "trousers"
    if "cargo" in t: return "cargo"
    if "chino" in t: return "chinos"
    if "short" in t: return "shorts"
    if "sweat" in t or "jogger" in t: return "sweats"
    return t.split(",")[0][:18] or "?"
def canon_foot(t,fs):
    s=((t or "")+" "+(fs or "")).lower()
    if "boot" in s: return "boots"
    if "sneaker" in s or "trainer" in s: return "sneakers"
    if "loafer" in s or "derby" in s or "oxford" in s: return "dress shoe"
    return "?"

def role(o, r):
    for g in (o.get("garments") or []):
        if g.get("role")==r: return g
    return None
def base_top(o):
    # the most 'base' upper layer: base_layer > top > mid_layer
    for r in ("base_layer","top","mid_layer"):
        g=role(o,r)
        if g: return g
    return None

def compile_run(run_dir):
    f=pathlib.Path(run_dir)/"observations.jsonl"
    if not f.exists(): return None
    obs=[json.loads(l) for l in open(f,encoding="utf-8")]
    looks=[]
    for o in obs:
        gar=o.get("garments") or []
        if len(gar)>10:   # likely a grid/collage that slipped the gate — flag, skip
            continue
        bt=base_top(o); bo=role(o,"bottom"); fo=role(o,"footwear")
        top_c = cclass(bt.get("color")) if bt else "?"
        bot_t = canon_bottom(bo.get("type")) if bo else "?"
        bot_c = cclass(bo.get("color")) if bo else "?"
        foot  = canon_foot(fo.get("type") if fo else "", o.get("footwear_summary"))
        looks.append({"sig":(top_c,bot_t,bot_c), "foot":foot,
                      "desc":f"{(bt.get('color') if bt else '?')} {(bt.get('type') if bt else 'top')} + "
                             f"{(bo.get('color') if bo else '?')} {(bo.get('type') if bo else 'bottom')} + {foot}",
                      "all_dark": top_c=="dark" and bot_c=="dark"})
    n=len(looks)
    if not n: return None
    groups=collections.defaultdict(list)
    for L in looks: groups[L["sig"]].append(L)
    all_dark=sum(1 for L in looks if L["all_dark"])
    return {"run":pathlib.Path(run_dir).name,"n":n,"all_dark":all_dark,
            "ways":sorted(groups.items(), key=lambda kv:-len(kv[1]))}

def show(c):
    print(f"\n{'='*74}\n{c['run']}  —  {c['n']} clean looks  |  all-dark base: {c['all_dark']}/{c['n']} ({c['all_dark']/c['n']*100:.0f}%)\n{'='*74}")
    for i,((tc,bt,bc),looks) in enumerate(c["ways"],1):
        feet=collections.Counter(L["foot"] for L in looks).most_common()
        feet_s=", ".join(f"{f}×{n}" for f,n in feet)
        print(f"  WAY {i} ({len(looks)} look{'s' if len(looks)>1 else ''}): {tc}-top + {bt} ({bc}) + [{feet_s}]")
        for L in looks[:2]: print(f"        e.g. {L['desc']}")

if __name__=="__main__":
    if sys.argv[1:]:
        c=compile_run(sys.argv[1]); show(c) if c else print("no obs at",sys.argv[1])
    else:
        for d in sorted(glob.glob("runs/lj/*")):
            c=compile_run(d)
            if c: show(c)
