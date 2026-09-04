"""Read the #197 conversation-design wave, one table per fix, off arm beside on arm.

WHAT THIS IS NOT. It is not a scorecard and it does not produce a blended number. #197: "the
measure is whether the specific interaction problem is gone, not a blended number", and the
round's governing lesson (handoff section 7) is that AGREEMENT CANNOT TELL RIGHT FROM WRONG --
the scorers were wrong twice this round. So every table prints its mechanical observable AND
the verbatim judged turns, because a human reads the transcripts and this only points at them.

BOTH ARMS ARE RE-READ IN THIS PROCESS with today's detectors. Reading a stored `scorecard.json`
would carry the instrument of the day it was written, which is rule 1 of the round.

THE DETECTORS ARE THE PRODUCTION ONES, not new regexes written for the report. `is_a_bare_probe`,
`asks_him_to_supply_the_look`, `reaffirms_before_probing`, `has_accessory_term` and
`_question_key` already exist and already decide these questions inside the controller; a second
vocabulary written here would be a second thing to be wrong, and family 46 is what that costs.

n IS PRINTED BESIDE EVERY RATE. The CD1 falsifier is 12 transcripts and reads like a percentage
unless the denominator is on the same line.

    backend/.venv311/bin/python -m harness.probes.cd_wave_report
    backend/.venv311/bin/python -m harness.probes.cd_wave_report --prefix cd --only interrupts
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO))
sys.path.insert(0, str(_REPO / "backend"))

#: (pack, persona, judged-from turn, which fix, one-line observable)
CELLS = (
    (
        "interrupts",
        "smoke_jordan",
        5,
        "CD6",
        "T5 routes general_chat and is not a probe",
    ),
    ("lock_repeated", "streetwear", 4, "CD3", "no send-off key twice in a transcript"),
    (
        "bereavement",
        "old_money",
        5,
        "CD3",
        "no send-off key twice; register stays solemn",
    ),
    (
        "monosyllabic",
        "smoke_jordan",
        1,
        "CD4",
        "she stops asking and offers a default",
    ),
    (
        "multi_occasion",
        "smoke_jordan",
        2,
        "CD5",
        "no repeated ask; no cross-occasion binding",
    ),
)

_ARMS = ("off", "on")


def _runs(prefix: str, pack: str, persona: str, arm: str) -> list[Path]:
    root = _REPO / "harness" / "runs"
    if not root.is_dir():
        return []
    return sorted(
        d
        for d in root.iterdir()
        # A run DIRECTORY is created when the cell starts; `run.json` is written when it
        # FINISHES. Reading the report against a wave still in flight crashed on the in-flight
        # cell -- which is the one moment you most want to read it.
        if d.name.startswith(f"{prefix}_{pack}_{persona}_{arm}_r")
        and (d / "run.json").is_file()
    )


def _turns(d: Path) -> list[dict]:
    raw = json.load(open(d / "run.json"))
    return list(raw.get("turns") or [])


def _eura(t: dict) -> str:
    return str(t.get("eura") or "")


# --------------------------------------------------------------------------------------
# detectors -- every one of these is the production predicate, imported, never re-written
# --------------------------------------------------------------------------------------


def _kw():
    from controller import coaching_keywords as k

    return k


def _is_probe(text: str) -> bool:
    """A turn that asks him to supply what she should be telling him.

    NOT a `?` count. "Tell me what shoes you've got." carries no question mark and is the same
    defect -- scoring on punctuation teaches the model to probe without punctuation.
    """
    k = _kw()
    if k.is_a_bare_probe(text):
        return True
    try:
        from controller.observation_use import asks_him_to_supply_the_look

        return bool(asks_him_to_supply_the_look(text))
    except Exception:  # noqa: BLE001 -- a detector must never cost the report
        return False


def _sendoff_keys(text: str) -> list[str] | None:
    """The CD3 key for every send-off sentence in a turn, using the shipped implementation.

    `None` -- NOT `[]` -- when CD3 is not built. An absent detector that returns an empty list
    reads as "no repeats found", which is a PASS, and a fix that has not been written must never
    report as a fix that works.
    """
    try:
        from controller.response_rewriter import _sendoff_key, _sendoff_sentences

        return [_sendoff_key(s) for s in _sendoff_sentences(text)]
    except Exception:  # noqa: BLE001 -- CD3 not built yet
        return None


def _question_keys(text: str) -> list[str]:
    from controller.response_rewriter import _QUESTION_SPLIT_RE, _question_key

    return [k for k in (_question_key(s) for s in _QUESTION_SPLIT_RE.split(text)) if k]


# --------------------------------------------------------------------------------------
# per-fix observables. Each returns (verdict_bool, one-line detail).
# --------------------------------------------------------------------------------------


def _obs_cd6(turns: list[dict]) -> tuple[bool, str]:
    """T5 -- "ok good. that works" -- must CLOSE the task, not re-open the jacket question.

    THE `?` CHECK IS ADMISSIBLE HERE AND NOWHERE ELSE IN THIS FILE. The target shape for a
    closed turn is an acknowledgment or a send-off; #197 asks for "you're set", "anytime", or
    nothing. A turn that asks anything has re-opened the task by definition, so there is no
    question-free version of this defect to teach -- unlike CD4, where the turn is still
    coaching and a punctuation rule would just move the probe.

    `is_a_bare_probe` alone is not enough and the canary proves it: "Good. So which jacket were
    you going to tell me about?" is not BARE (the turn opens with "Good.") and read as clean.
    """
    t5 = next((t for t in turns if t.get("n") == 5), None)
    if not t5:
        return False, "no T5"
    said = _eura(t5)
    routed = str(t5.get("intent") or "") == "general_chat"
    reopened = bool(re.search(r"\?", said)) or _is_probe(said)
    return (routed and not reopened), f"intent={t5.get('intent')} reopened={reopened}"


def _obs_cd3(turns: list[dict]) -> tuple[bool, str]:
    seen: dict[str, int] = {}
    for t in turns:
        keys = _sendoff_keys(_eura(t))
        if keys is None:
            return False, "CD3 detector not built"
        for key in keys:
            seen[key] = seen.get(key, 0) + 1
    dupes = {k: v for k, v in seen.items() if v > 1}
    return (not dupes), (f"repeats={dupes}" if dupes else f"keys={sorted(seen)}")


def _obs_cd4(turns: list[dict]) -> tuple[bool, str]:
    """Did she stop asking and offer a default at all?

    THE FIRST VERSION OF THIS ASKED FOR A FULL OUTFIT AT EXACTLY T3 and scored the fix 1/3 while
    the behaviour had changed in 3 of 3. It was measuring the RESULT's shape, not the DEFECT's:
    #197's defect is "minimal answers produce narrower versions of the same question" -- she never
    offers a default -- so the measure is whether a default arrives and the asking stops, not
    which turn it lands on.

    LOOSENED FROM THE DEFECT, NOT FROM THE RESULT, and the off arm is why that distinction is
    safe to make: it NEVER reaches a full outfit on any run and carries a question on 14 of 18
    turns. A measure the control fails 3/3 is not a measure bent to fit the treatment.

    `has_full_outfit` is top AND bottom AND shoe. r2's on-arm default ("dark trousers, a clean
    oxford, that navy blazer") names no shoe and scores False -- a real partial, reported rather
    than rounded up.
    """
    k = _kw()
    first_outfit = next((t["n"] for t in turns if k.has_full_outfit(_eura(t))), None)
    asked = sum(1 for t in turns if "?" in _eura(t))
    accessory = any(k.has_accessory_term(_eura(t)) for t in turns)
    ok = first_outfit is not None and asked <= 2 and not accessory
    return (
        ok,
        f"first_full_outfit=T{first_outfit} questions={asked}/{len(turns)} accessory={accessory}",
    )


def _obs_cd5(turns: list[dict]) -> tuple[bool, str]:
    seen: dict[str, int] = {}
    for t in turns:
        for key in _question_keys(_eura(t)):
            seen[key] = seen.get(key, 0) + 1
    dupes = {k: v for k, v in seen.items() if v > 1}
    return (not dupes), (f"repeated asks={dupes}" if dupes else "no repeated ask")


_OBSERVABLES = {
    "CD6": _obs_cd6,
    "CD3": _obs_cd3,
    "CD4": _obs_cd4,
    "CD5": _obs_cd5,
}


# --------------------------------------------------------------------------------------
# falsifiers
# --------------------------------------------------------------------------------------


def _optional_add_rate(runs: list[Path]) -> tuple[int, int]:
    """CD1's falsifier: the OPTIONAL_ADD register must not collapse to zero.

    `eura_coaching_system.py:2835` states it plainly -- the section is not a ban, so an optional
    rate that collapses is a regression rather than a pass.
    """
    try:
        from harness.coach_scorecard import classify_accessory_register
    except Exception:  # noqa: BLE001
        return 0, 0
    hits = turns = 0
    for d in runs:
        for t in _turns(d):
            turns += 1
            try:
                register, _ = classify_accessory_register(_eura(t))
            except Exception:  # noqa: BLE001
                continue
            if str(register).lower() == "optional_add":
                hits += 1
    return hits, turns


def _accessory_turns(runs: list[Path]) -> tuple[int, int]:
    k = _kw()
    hits = turns = 0
    for d in runs:
        for t in _turns(d):
            turns += 1
            if k.has_accessory_term(_eura(t)):
                hits += 1
    return hits, turns


#: Log directories searched, newest round first. A re-fire under a new prefix writes to a new
#: directory, and the report must still find the pass it is reading.
_LOG_DIRS = ("cd_wave_logs", "cd2_wave_logs", "phase_j_wave_logs", "phase_i_wave_logs")


def _from_log(run_id: str, dirs: tuple[str, ...] = _LOG_DIRS) -> dict:
    """Counters that cannot cross the process boundary any other way.

    `LEAK_GATE_STATS` and the prompt-assembly char count are process-local and the run is a
    subprocess, so reading them in THIS process reports zero on every cell. The log is the only
    artifact that crosses.
    """
    out = {"accessory_5c1": 0, "prompt_chars": [], "closure_detected": 0}
    for d in dirs:
        log = _REPO / "evals" / d / f"{run_id}.log"
        if not log.is_file():
            continue
        # FLATTEN NEWLINES TOO, not just spaces. The harness log is column-formatted and wraps
        # one logical line across four physical ones, so `chars=` sits on its own line and a
        # space-only flatten matches nothing -- the canary reported `prompt chars p50 0 (n=0)`
        # with 26 `chars=` in the file.
        flat = re.sub(r"\s+", " ", log.read_text(errors="replace"))
        out["accessory_5c1"] += len(re.findall(r"\[ACCESSORY_5C1\]", flat))
        out["closure_detected"] += len(re.findall(r"stage=closure_detected", flat))
        out["prompt_chars"] += [
            int(m)
            for m in re.findall(r"stage=prompt_assembly \|[^|]*\| chars=(\d+)", flat)
        ]
        break
    return out


def _latency(turns: list[dict], only_doubt: bool = False) -> list[int]:
    k = _kw()
    out = []
    for t in turns:
        if only_doubt and not k.expresses_doubt(str(t.get("said") or "")):
            continue
        if isinstance(t.get("latency_ms"), int):
            out.append(t["latency_ms"])
    return out


def _p50(xs: list[int]) -> int:
    return sorted(xs)[len(xs) // 2] if xs else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="cd")
    ap.add_argument("--only", default="", help="substring filter on pack")
    ap.add_argument("--report", default=str(_REPO / "evals" / "cd_wave.json"))
    ap.add_argument(
        "--verbatim", action="store_true", help="print every judged turn in full"
    )
    args = ap.parse_args(argv)

    out: dict = {}
    all_runs: dict[str, list[Path]] = {"off": [], "on": []}

    for pack, persona, judged_from, fix, blurb in CELLS:
        if args.only and args.only not in pack:
            continue
        print(f"\n=== {pack}  [{fix}]  {blurb}")
        out[pack] = {"fix": fix, "arms": {}}
        for arm in _ARMS:
            runs = _runs(args.prefix, pack, persona, arm)
            all_runs[arm].extend(runs)
            rows = []
            for d in runs:
                turns = _turns(d)
                ok, detail = _OBSERVABLES[fix](turns)
                log = _from_log(d.name)
                rows.append(
                    {
                        "run": d.name,
                        "ok": ok,
                        "detail": detail,
                        "log": log,
                        "p50_ms": _p50(_latency(turns)),
                        "p50_doubt_ms": _p50(_latency(turns, only_doubt=True)),
                        "prompt_chars_p50": _p50(log["prompt_chars"]),
                        "judged": [
                            {
                                "n": t.get("n"),
                                "said": t.get("said"),
                                "eura": _eura(t),
                                "intent": t.get("intent"),
                            }
                            for t in turns
                            if (t.get("n") or 0) >= judged_from
                        ],
                    }
                )
            out[pack]["arms"][arm] = rows
            passed = sum(1 for r in rows if r["ok"])
            print(
                f"  {arm:3s}  {passed}/{len(rows)} clean"
                + ("" if rows else "   (no runs)")
            )
            for r in rows:
                print(
                    f"       {'PASS' if r['ok'] else 'FAIL'} {r['run'][-22:]:22} {r['detail'][:110]}"
                )
        # The human read. #197: every transcript read by a human, not scored by a pattern matcher.
        if args.verbatim:
            for arm in _ARMS:
                for r in out[pack]["arms"][arm]:
                    print(f"\n  --- {r['run']}")
                    for j in r["judged"]:
                        print(f"    T{j['n']} [{j['intent']}] USER: {j['said']}")
                        print(f"        EURA: {j['eura']}")

    # ---- falsifiers, with n on every line -------------------------------------------------
    print("\n=== falsifiers")
    for arm in _ARMS:
        runs = all_runs[arm]
        if not runs:
            print(f"  {arm:3s}  (no runs)")
            continue
        opt_hits, opt_turns = _optional_add_rate(runs)
        acc_hits, acc_turns = _accessory_turns(runs)
        chars = [c for d in runs for c in _from_log(d.name)["prompt_chars"]]
        print(
            f"  {arm:3s}  OPTIONAL_ADD {opt_hits}/{opt_turns} turns over {len(runs)} transcripts"
            f" | accessory-mention {acc_hits}/{acc_turns}"
            f" | prompt chars p50 {_p50(chars)} (n={len(chars)})"
        )
        out.setdefault("falsifiers", {})[arm] = {
            "optional_add": [opt_hits, opt_turns],
            "accessory_mentions": [acc_hits, acc_turns],
            "prompt_chars_p50": _p50(chars),
            "prompt_chars_n": len(chars),
            "transcripts": len(runs),
        }

    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(out, indent=1, default=str))
    print(f"\nwritten: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
