#!/usr/bin/env python3
"""The build-or-drop decider: AUTHORED-cold rule (strong model, no data) vs MINED reality (real Pinterest,
2 query types merged per cell). For each cell, prints the cold rule beside the mined distributions
(top colors/types, bottoms, footwear). If they match -> model already knows it -> drop the mine.
If the mine reveals non-obvious specifics the cold rule missed/got wrong -> build. Founder judges the diffs.
Run: python compare_mine_vs_authored.py
"""
import json, glob, pathlib, collections, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from compile_ways import cclass, canon_bottom, canon_foot, role, base_top  # noqa

CELLS=["wide-leg-trousers","cowboy-boots","olive-trousers","burgundy-trousers","chunky-sneakers","carpenter-pants"]
AUTH=json.load(open(pathlib.Path(__file__).parent.parent.parent/"backend"/"tests"/"_author_cold.json"))

def merged_obs(cell):
    obs=[]
    for d in glob.glob(f"runs/avm/{cell}-q*"):
        f=pathlib.Path(d)/"observations.jsonl"
        if f.exists():
            for l in open(f,encoding="utf-8"):
                o=json.loads(l)
                if len(o.get("garments") or [])<=10: obs.append(o)   # grid guard
    return obs

def top(counter,k=7): return ", ".join(f"{v}×{n}" for v,n in counter.most_common(k)) or "—"

def main():
    for cell in CELLS:
        obs=merged_obs(cell)
        tcol=collections.Counter(); ttyp=collections.Counter(); bot=collections.Counter(); foot=collections.Counter()
        for o in obs:
            bt=base_top(o); bo=role(o,"bottom"); fo=role(o,"footwear")
            if bt and bt.get("color"): tcol[bt["color"].lower().strip()]+=1
            if bt and bt.get("type"): ttyp[bt["type"].lower().split(",")[0].strip()]+=1
            if bo: bot[f"{canon_bottom(bo.get('type'))}({cclass(bo.get('color'))})"]+=1
            foot[canon_foot(fo.get("type") if fo else "", o.get("footwear_summary"))]+=1
        print("="*92)
        print(f"CELL: {cell}   (mined n={len(obs)})")
        print(f"  AUTHORED-cold: {AUTH.get(cell,'').strip()}")
        print(f"  MINED top colors: {top(tcol)}")
        print(f"  MINED top types:  {top(ttyp)}")
        print(f"  MINED bottoms:    {top(bot)}")
        print(f"  MINED footwear:   {top(foot)}")
        print()
if __name__=="__main__":
    main()
