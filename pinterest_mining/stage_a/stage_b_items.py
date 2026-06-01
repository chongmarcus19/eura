#!/usr/bin/env python3
"""Stage B (item granularity) — induce "how to wear X" pairing consensus per item.

Groups observations by their queried item (source.target_conditions.item), then aggregates the
OTHER roles into a pairing consensus with SUPPORT COUNTS. Reports honest distributions, never
absolute rules — if brown jackets pair with brown shoes 3/5 and black boots 2/5, it says so.

This is the item/combination unit (per the altitude pivot): grounded, current, "how do I wear my
leather jacket" knowledge — NOT abstract aesthetic principles. Every number traces to observed pins.

Usage:  python stage_b_items.py     # reads runs/*/observations.jsonl -> item_consensus.jsonl + report
"""
import json, glob, collections

BASE_ROLES = {"base_layer", "mid_layer", "top"}   # the layer(s) under/around the hero item
BOTTOM_ROLES = {"bottom"}
FOOT_ROLES = {"footwear"}
MIN_SUPPORT = 3


def load_corpus():
    obs = []
    for f in glob.glob("runs/*/observations.jsonl"):
        for line in open(f, encoding="utf-8"):
            obs.append(json.loads(line))
    return obs


def item_of(o):
    return ((o.get("source", {}).get("target_conditions") or {}).get("item"))


def color_family(c):
    if isinstance(c, list):
        c = c[0] if c else ""
    c = (c or "").lower()
    fams = [("brown/warm", ("brown", "tan", "camel", "chocolate", "cognac", "rust")),
            ("black", ("black", "charcoal")),
            ("white/neutral", ("white", "cream", "ecru", "oatmeal", "ivory", "beige")),
            ("grey", ("grey", "gray")),
            ("blue/denim", ("blue", "indigo", "denim", "navy")),
            ("green", ("olive", "green", "khaki"))]
    for name, words in fams:
        if any(w in c for w in words):
            return name
    return c or "other"


def garments(o, roles):
    return [g for g in o.get("garments", []) if g.get("role") in roles]


def hero(o, item):
    words = [w for w in (item or "").lower().split() if len(w) > 2]
    for g in o.get("garments", []):
        t = (g.get("type") or "").lower()
        if words and all(w in t for w in words):
            return g
    for g in o.get("garments", []):           # fallback: the outer layer
        if g.get("role") == "outer":
            return g
    return None


def top_counts(counter, k=5):
    return [{"value": v, "n": n} for v, n in counter.most_common(k)]


def consensus(item, group):
    n = len(group)
    base_type, base_color = collections.Counter(), collections.Counter()
    bot_type, bot_color = collections.Counter(), collections.Counter()
    foot_type = collections.Counter()
    proportion = collections.Counter()
    tonal = collections.defaultdict(collections.Counter)   # hero color family -> footwear color family
    register = collections.Counter()

    for o in group:
        for g in garments(o, BASE_ROLES):
            if g.get("type"): base_type[g["type"].lower()] += 1
            if g.get("color"): base_color[color_family(g["color"])] += 1
        for g in garments(o, BOTTOM_ROLES):
            if g.get("type"): bot_type[g["type"].lower()] += 1
            if g.get("color"): bot_color[color_family(g["color"])] += 1
        feet = garments(o, FOOT_ROLES)
        for g in feet:
            if g.get("type"): foot_type[g["type"].lower()] += 1
        proportion[(o.get("proportion") or "").lower()] += 1
        # tonal: hero item color family -> footwear color family
        h = hero(o, item)
        if h and feet:
            tonal[color_family(h.get("color"))][color_family(feet[0].get("color"))] += 1
        # register: leather/boot/loafer => classic ; sneaker => street
        ft = " ".join(g.get("type", "").lower() for g in feet)
        if any(w in ft for w in ("boot", "loafer", "derby", "clog", "sandal")):
            register["leather footwear (classic register)"] += 1
        elif "sneaker" in ft:
            register["sneakers (street register)"] += 1

    return {
        "item": item,
        "support": n,
        "base_layer_types": top_counts(base_type),
        "base_layer_color_family": top_counts(base_color),
        "bottom_types": top_counts(bot_type),
        "bottom_color_family": top_counts(bot_color),
        "footwear_types": top_counts(foot_type),
        "proportion": top_counts(proportion),
        "register_dial": top_counts(register),
        "tonal_hero_to_footwear": {hk: dict(fc) for hk, fc in tonal.items()},
    }


def main():
    obs = load_corpus()
    by_item = collections.defaultdict(list)
    for o in obs:
        it = item_of(o)
        if it:
            by_item[it].append(o)

    print(f"corpus: {len(obs)} observations; {len(by_item)} item-keyed groups\n")
    out = []
    for item, group in sorted(by_item.items(), key=lambda kv: -len(kv[1])):
        if len(group) < MIN_SUPPORT:
            print(f"(skip '{item}': only {len(group)} obs < {MIN_SUPPORT})")
            continue
        c = consensus(item, group)
        out.append(c)
        print(f"===== HOW TO WEAR: {item}  (support {c['support']}) =====")
        def line(label, items):
            s = ", ".join(f"{d['value']} ({d['n']})" for d in items if d['value'])
            print(f"  {label:20s} {s}")
        line("base layer", c["base_layer_color_family"])
        line("  base types", c["base_layer_types"])
        line("bottoms (tone)", c["bottom_color_family"])
        line("  bottom types", c["bottom_types"])
        line("footwear", c["footwear_types"])
        line("register dial", c["register_dial"])
        line("proportion", c["proportion"])
        print(f"  tonal (hero->shoe): {json.dumps(c['tonal_hero_to_footwear'])}")
        print()

    with open("item_consensus.jsonl", "w", encoding="utf-8") as fh:
        for c in out:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"wrote item_consensus.jsonl ({len(out)} items)")


if __name__ == "__main__":
    main()
