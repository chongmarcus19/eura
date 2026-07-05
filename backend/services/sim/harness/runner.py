"""Runner — drive a batch of episodes, write the JSONL log + a flags digest (plan §2.5 / §5.4).

Mirrors `mart_sim`'s JSONL-is-the-source-of-truth + digest pattern. One line per episode; the
digest ranks flags by frequency across the batch (the learning read: run many -> read the top
flags -> the next constraint/fix). Reports are flat dated files + INDEX + git — no dashboard until
flat files can't answer the question (the skill's own rule).

Offline by construction: `run_batch` just awaits `Episode.run()` on each injected episode; nothing
here imports the live stack. The CLI (`scripts/run_sim_harness.py`) builds live episodes.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any


async def run_batch(episodes: list[Any]) -> list[dict[str, Any]]:
    """Run each episode sequentially (capture serializes on in-process CPU CV; §8). A single
    episode that raises is recorded as an error row rather than sinking the whole batch."""
    results: list[dict[str, Any]] = []
    for ep in episodes:
        try:
            results.append(await ep.run())
        except Exception as exc:  # keep the batch going; the runner reports the failure
            results.append(
                {
                    "persona_id": getattr(getattr(ep, "persona", None), "persona_id", None),
                    "slug": getattr(getattr(ep, "persona", None), "slug", None),
                    "variant": getattr(getattr(ep, "persona", None), "variant", None),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    return results


def write_episode_log(results: list[dict[str, Any]], path: str | Path) -> str:
    """Write the batch as JSONL — the replayable source of truth (one line per episode)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        for rec in results:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    return str(p)


def _mean(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 4) if vals else None


def _overall(result: dict[str, Any], stage: str) -> float | None:
    return (((result.get(stage) or {}).get("grade") or {}).get("aggregate") or {}).get("overall")


def digest(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Rank flags across the batch + summarize grades, split blank vs onboarded (the v1 axis)."""
    ok = [r for r in results if not r.get("error")]
    errors = [r for r in results if r.get("error")]

    cap_flags: Counter = Counter()
    coach_flags: Counter = Counter()
    feed_flags: Counter = Counter()
    for r in ok:
        cap_flags.update((r.get("capture", {}).get("grade", {}) or {}).get("flags", []))
        coach_flags.update((r.get("coaching", {}).get("grade", {}) or {}).get("flags", []))
        feed_flags.update((r.get("feed", {}).get("grade", {}) or {}).get("flags", []))

    def _stage_means(subset: list[dict[str, Any]]) -> dict[str, float | None]:
        return {
            "capture": _mean([_overall(r, "capture") for r in subset]),
            "coaching": _mean([_overall(r, "coaching") for r in subset]),
            "feed": _mean([_overall(r, "feed") for r in subset]),
        }

    onboarded = [r for r in ok if r.get("variant") == "onboarded"]
    blank = [r for r in ok if r.get("variant") == "blank"]

    # closet-awareness is REPORTED (no gate yet, §4 exit criterion) — surface it explicitly.
    closet_aware = [
        axis.get("score")
        for r in ok
        for axis in ((r.get("feed", {}).get("grade", {}) or {}).get("axes", []))
        if axis.get("name") == "closet_awareness" and axis.get("applicable")
    ]

    return {
        "episodes": len(results),
        "ok": len(ok),
        "errors": [{"slug": e.get("slug"), "error": e.get("error")} for e in errors],
        "means_all": _stage_means(ok),
        "means_onboarded": _stage_means(onboarded),
        "means_blank": _stage_means(blank),
        "closet_awareness_rate": _mean(closet_aware),
        "top_capture_flags": cap_flags.most_common(10),
        "top_coaching_flags": coach_flags.most_common(10),
        "top_feed_flags": feed_flags.most_common(10),
        "judge_caveat": "coaching judge is same-family — directional, not ground truth (plan D4)",
    }


def render_report(results: list[dict[str, Any]], dig: dict[str, Any], *, title: str = "Sim harness round") -> str:
    """A compact Markdown readout (the buildloop flat-file convention, extended with capture + feed)."""
    lines = [f"# {title}", "", f"Episodes: {dig['episodes']} ({dig['ok']} ok, {len(dig['errors'])} errored)", ""]
    lines += ["## Means (0-1, higher better)", ""]
    lines += ["| variant | capture | coaching | feed |", "|---|---|---|---|"]
    for label, key in (("all", "means_all"), ("onboarded", "means_onboarded"), ("blank", "means_blank")):
        m = dig[key]
        lines.append(f"| {label} | {m['capture']} | {m['coaching']} | {m['feed']} |")
    lines += ["", f"Closet-awareness rate (reported, no gate yet): **{dig['closet_awareness_rate']}**", ""]
    for name, key in (("Capture", "top_capture_flags"), ("Coaching", "top_coaching_flags"), ("Feed", "top_feed_flags")):
        lines += [f"## Top {name} flags", ""]
        lines += [f"- `{flag}` x{n}" for flag, n in dig[key]] or ["- (none)"]
        lines.append("")
    lines += ["## Per-episode", ""]
    for r in results:
        if r.get("error"):
            lines.append(f"- **{r.get('slug')}** — ERROR: {r['error']}")
            continue
        cov = _overall(r, "capture")
        coach = _overall(r, "coaching")
        feed = _overall(r, "feed")
        lines.append(
            f"- **{r['slug']}** ({r['variant']}) — capture {cov} · coaching {coach} · feed {feed} · flags {r.get('flags')}"
        )
    lines += ["", f"> {dig['judge_caveat']}"]
    return "\n".join(lines)


def write_report(
    results: list[dict[str, Any]], dig: dict[str, Any], path: str | Path, *, title: str = "Sim harness round"
) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_report(results, dig, title=title), encoding="utf-8")
    return str(p)
