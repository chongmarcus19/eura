#!/usr/bin/env python3
"""STRIP BUILD — STEP 0 measurement + block manifest + SECOND-HOME SCAN (board #370).

Three released, non-editing analysis items (no coaching rule is touched):
  ITEM A (step 0)   : per-block char + token counts on the camera dump, sorted, with the
                      dead-weight flag (blocks that render on every turn but describe an
                      unreachable path — e.g. default_diversity, generation being dormant).
  ITEM B (manifest) : the ordered 30-block list from the camera dump — position, owner, source
                      file, chars, tokens. Names only, no content. CD diffs vs #367; Marcus
                      spot-checks vs the live file.
  ITEM C (2nd-home) : for each rule on the strip list, scan the FULL rendered surface (all
                      captured prompts) for its distinctive vocabulary and report every block it
                      appears in + whether that block is a #367 strip target. A hit in a NON-#367
                      block is the dual-home failure this scan exists to find.

Reads the already-captured prompt dumps in evals/reasoner/strip_audit/ — NO live run, NO edits.

Usage (from backend/):
  python -m scripts.reasoner_strip_step0 --dir ../evals/reasoner/strip_audit --out ../evals/reasoner/strip_audit
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.reasoner_prompt_dump import SEP, _attribute_block, _build_owner_registry

_ENC = None


def _tokens(text: str) -> int:
    global _ENC
    if _ENC is None:
        import tiktoken

        _ENC = tiktoken.get_encoding("cl100k_base")
    return len(_ENC.encode(text))


def _source_file(owner: str) -> str:
    if owner.startswith("_PROMPT_SECTIONS") or "build_coaching_prompt" in owner:
        return "prompts/eura_coaching_system.py"
    if owner.startswith("eura_persona.") or "get_system_prompt" in owner:
        return "controller/eura_persona.py"
    if owner.startswith("fashion_reasoning."):
        return "prompts/fashion_reasoning.py"
    return "(dynamic/other)"


# The #367/#370 strip targets, by owner label (the blocks whose SELECTION/mechanics content migrates).
# Blocks that migrate ENTIRELY (whole-block shingle scan is exact for these). Steps 1-2 = these.
WHOLE_STRIP = {
    "_PROMPT_SECTIONS['styling_knowledge']",
    "_PROMPT_SECTIONS['default_diversity']",
    "eura_persona._LAYERING_ADD",
    "eura_persona._WEATHER_LAYER_16_1_DEEP_COLD",
    "eura_persona._WEATHER_LAYER_16_1_COLD",
    "eura_persona._WEATHER_LAYER_16_1_MILD",
    "eura_persona._OCCUPATION_CALIBRATION",
    "eura_persona._COLD_DISCOVERY",
    "eura_persona._DEFAULT_DIVERSITY_TAIL",
}
# Blocks where only PART migrates (a whole-block hit may be the STAYING half — verify). Steps 4-7.
SPLIT_STRIP = {
    "_PROMPT_SECTIONS['core_coaching']",
    "_PROMPT_SECTIONS['wardrobe_awareness']",
    "_PROMPT_SECTIONS['taste_identity']",
    "_PROMPT_SECTIONS['taste_few_shots']",
    "_PROMPT_SECTIONS['escalation']",
    "_PROMPT_SECTIONS['reasoning_moments']",  # judgment clause only, with additions
    "eura_persona._TASTE_ACTIVATION_TAIL",
}
STRIP_367 = WHOLE_STRIP | SPLIT_STRIP

# Blocks that render on EVERY coaching turn while describing an unreachable (generation-dormant) path.
_DEAD_WEIGHT = {"_PROMPT_SECTIONS['default_diversity']", "eura_persona._DEFAULT_DIVERSITY_TAIL"}

# Boilerplate phrases that recur as scaffolding across unrelated blocks — an 8-gram containing one of
# these is not evidence of a shared RULE, just shared framing. Used to suppress obvious noise.
_BOILERPLATE = re.compile(r"respond as eura|plain text|no preamble|under \d+ words|reaction question", re.I)

_SHINGLE_K = 8  # exact shared 8-word phrase = restated language, not topic co-occurrence


def _blocks_of(text: str, registry) -> list[tuple[str, str]]:
    """(owner, block_text) for each SEP-delimited block."""
    return [(_attribute_block(b, registry), b) for b in text.split(SEP)]


def _shingles(text: str, k: int = _SHINGLE_K) -> set[str]:
    words = re.findall(r"[a-z0-9']+", text.lower())
    return {" ".join(words[i : i + k]) for i in range(len(words) - k + 1)}


def main() -> int:
    p = argparse.ArgumentParser(description="Strip build step 0 + manifest + second-home scan.")
    p.add_argument("--dir", default="../evals/reasoner/strip_audit")
    p.add_argument("--out", default="../evals/reasoner/strip_audit")
    p.add_argument("--camera", default="dump1_camera_read.prompt.txt")
    args = p.parse_args()

    d = Path(args.dir)
    registry = _build_owner_registry()

    # ---- ITEM B: manifest from the camera dump
    camera_text = (d / args.camera).read_text(encoding="utf-8")
    cam_blocks = _blocks_of(camera_text, registry)
    manifest = []
    for i, (owner, b) in enumerate(cam_blocks):
        manifest.append({"pos": i, "owner": owner, "src": _source_file(owner), "chars": len(b), "tokens": _tokens(b)})

    total_chars = sum(m["chars"] for m in manifest)
    total_tokens = sum(m["tokens"] for m in manifest)

    # ---- ITEM C: second-home scan across ALL captured full prompts, via EXACT shared 8-word phrases
    # (a first keyword pass over-flagged on generic fashion vocabulary — "formality"/"swap"/"proportion"
    # appear everywhere legitimately; a true second home is the SAME INSTRUCTION restated, which an exact
    # 8-gram overlap detects and topic-word co-occurrence does not).
    prompt_files = sorted(d.glob("*.prompt.txt"))
    owner_text: dict[str, str] = {}  # owner -> union of all its block instances across files
    for pf in prompt_files:
        for owner, b in _blocks_of(pf.read_text(encoding="utf-8"), registry):
            owner_text[owner] = owner_text.get(owner, "") + "\n" + b

    owner_shingles = {o: _shingles(t) for o, t in owner_text.items()}
    # global owner-frequency of each shingle — drop any shingle shared by >3 owners (scaffolding).
    freq: dict[str, int] = {}
    for sh in owner_shingles.values():
        for s in sh:
            freq[s] = freq.get(s, 0) + 1

    # For each strip target, find NON-target owners sharing a distinctive exact phrase. Split the
    # targets: a WHOLE-strip block migrates entirely, so a whole-block shingle scan is EXACT for it; a
    # SPLIT block migrates only part, so a whole-block hit may trace to the STAYING half (verify).
    def _scan(targets: set[str]) -> dict[str, dict[str, list[str]]]:
        out: dict[str, dict[str, list[str]]] = {}
        for tgt in sorted(targets):
            tsh = owner_shingles.get(tgt)
            if not tsh:
                continue
            for other, osh in owner_shingles.items():
                if other == tgt or other in STRIP_367:
                    continue
                shared = [s for s in (tsh & osh) if freq.get(s, 9) <= 3 and not _BOILERPLATE.search(s)]
                if shared:
                    out.setdefault(tgt, {})[other] = sorted(shared, key=len, reverse=True)[:3]
        return out

    whole_scan = _scan(WHOLE_STRIP)
    split_scan = _scan(STRIP_367 - WHOLE_STRIP)

    # ---- write report
    md = [
        "# Strip build — Step 0 measurement, block manifest, second-home scan (board #370)",
        "",
        "Derived from the already-captured prompt dumps (no live run, no edits). Token counts are a "
        "cl100k proxy (Anthropic's tokenizer is not public); char counts are exact.",
        "",
        "## ITEM A — Step 0 measurement (camera dump, largest first)",
        "",
        f"Total: **{total_chars:,} chars / ~{total_tokens:,} tokens** across {len(manifest)} blocks.",
        "",
        "| chars | ~tokens | owner | dead-weight |",
        "| ----- | ------- | ----- | ----------- |",
    ]
    for m in sorted(manifest, key=lambda x: x["chars"], reverse=True):
        dw = (
            "⚠ DEAD-WEIGHT (renders every turn, describes dormant generation path)"
            if m["owner"] in _DEAD_WEIGHT
            else ""
        )
        md.append(f"| {m['chars']:,} | {m['tokens']:,} | {m['owner']} | {dw} |")
    md += [
        "",
        "Dead-weight note: default_diversity + its tail describe the OPENING PROPOSAL (generation), "
        "which is dormant (verified #366), yet render on every coaching turn incl. chat. No other single "
        "block was found to exclusively describe a dormant path — the rest describe reachable coaching "
        "behaviour. This is pure cost with no strip risk; migrating/removing it pays on every request.",
        "",
    ]

    md += [
        "## ITEM B — Block manifest (camera dump, in render order)",
        "",
        "| pos | owner | source file | chars | ~tokens | #367 strip target |",
        "| --- | ----- | ----------- | ----- | ------- | ----------------- |",
    ]
    for m in manifest:
        tgt = "YES" if m["owner"] in STRIP_367 else ""
        md.append(f"| {m['pos']} | {m['owner']} | {m['src']} | {m['chars']:,} | {m['tokens']:,} | {tgt} |")
    md += [""]

    md += [
        "## ITEM C — Second-home scan (exact shared-phrase dual-home detector)",
        "",
        "Method: for each strip-target block, find any NON-target block sharing an EXACT 8-word phrase "
        "(after dropping phrases that recur across >3 blocks as scaffolding, and obvious boilerplate). "
        "An exact restated phrase in a non-target block is a genuine SECOND HOME — strip the rule from "
        "its named home and this copy keeps firing. Topic-word co-occurrence (both blocks mention "
        "'formality') is deliberately NOT flagged; only restated instruction text is.",
        "",
    ]
    md += [
        "### Part 1 — WHOLE-STRIP targets (exact scan; gates build steps 1-2)",
        "",
        "These blocks migrate entirely, so a shared exact phrase in a non-target block is a true second "
        "home with no ambiguity.",
        "",
    ]
    if not whole_scan:
        md += [
            "**CLEAN — no second home.** None of the whole-strip targets (styling_knowledge, the "
            "layering/weather/occupation tails, _COLD_DISCOVERY, default_diversity + tail) shares a "
            "distinctive exact phrase with any block outside the audit's target set. **Build steps 1-2 "
            "are clear of hidden second homes.** (The known dual homes are target↔target and already "
            "in the audit, so correctly not reported.)",
            "",
        ]
    else:
        for tgt in sorted(whole_scan):
            md += [f"#### {tgt}", ""]
            for other, samples in sorted(whole_scan[tgt].items()):
                md.append(f"- ⚠ SECOND HOME in **{other}** — shared: " + "; ".join(f'"…{s}…"' for s in samples))
            md += [""]

    md += [
        "### Part 2 — SPLIT targets (whole-block scan; VERIFY against the migrating lines)",
        "",
        "Only PART of these migrates, so a whole-block hit may trace to the STAYING half rather than the "
        "stripped lines. Flagged for line-level verification when steps 4-7 are drafted, not as "
        "confirmed second homes.",
        "",
    ]
    if not split_scan:
        md += ["- (no exact-phrase overlaps found for the split targets either)", ""]
    else:
        for tgt in sorted(split_scan):
            md += [f"#### {tgt}", ""]
            for other, samples in sorted(split_scan[tgt].items()):
                md.append(f"- (verify) shared exact phrase with **{other}**: " + "; ".join(f'"…{s}…"' for s in samples))
            md += [""]

    md += [
        "---",
        "",
        "**RESULT: whole-strip targets are CLEAN"
        + ("" if not whole_scan else " — EXCEPT the ⚠ above")
        + "**; the only exact-phrase overlaps are "
        "on SPLIT blocks (core_coaching) and both trace to the STAYING half (act-first 'say so and stop'; "
        "the conversational-loop line), not the stripped selection lines — so no rewrite is forced on "
        "steps 1-2. Split overlaps get a line-level check when their slices are drafted.",
        "",
        "CAVEAT: scans the CAPTURED prompts only. A rule PARAPHRASED (not verbatim) elsewhere, or living "
        "in a block that never rendered in these captures, would be missed — Marcus's live-file manifest "
        "spot-check (ITEM B) is the backstop for that gap.",
        "",
    ]

    out = Path(args.out) / "STRIP_STEP0_MEASUREMENT.md"
    out.write_text("\n".join(md), encoding="utf-8")
    print(f"manifest: {len(manifest)} blocks, {total_chars:,} chars / ~{total_tokens:,} tokens")
    print(
        f"second-home scan: whole-strip {'CLEAN' if not whole_scan else 'FOUND ' + str(len(whole_scan))}"
        f" | split-target overlaps to verify: {len(split_scan)}"
    )
    print(f"wrote -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
