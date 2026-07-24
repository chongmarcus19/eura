"""Read-only: what prompt-cache thrash costs, from a driven-arc log.

Measurement tool. It imports nothing from the coaching path and mutates nothing —
it parses the `[PIPELINE] stage=coaching_llm` lines that `services/llm/persona_client.py`
has emitted since #433, and the `stage=prompt_assembly` lines above them, and reports:

  1. ECONOMICS — miss rate, tokens rewritten, dollars, and the latency delta between
     a cache-hit turn and a cache-write turn.
  2. ATTRIBUTION — each call annotated with the session and the prompt-assembly
     signals that changed on it, so a WRITE can be traced to what moved.

Usage:
    python -m services.sysmodel.collect_driven /tmp/arc.json > /tmp/arc.log 2>&1
    python scripts/cache_thrash_audit.py /tmp/arc.log

Why parse a log instead of the collector's JSON artifact: `collect_driven`'s
`_TURN_ALLOWLIST` is a privacy allowlist and does not carry the cache fields.
The log does. Nothing here reads user text — only counters.

Pricing is Claude Sonnet 4.6 (the coaching route, see services/llm/model_router.py):
$3.00/MTok input, cache write at 1.25x = $3.75/MTok, cache read at 0.1x = $0.30/MTok.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

IN_PER_TOK = 3.00 / 1_000_000
WRITE_PER_TOK = 3.75 / 1_000_000
READ_PER_TOK = 0.30 / 1_000_000

# rich wraps each log record at the terminal width and appends "file.py:NNN" to the
# FIRST physical line only. Records are rejoined before matching, or every field
# regex silently misses on a wrapped line.
_SRC_SUFFIX = re.compile(r"\s+[\w./-]+\.py:\d+\s*$")
_LEVEL = re.compile(r"^\s*(?:\S+\s+)?(INFO|WARNING|ERROR|DEBUG)\s+")

_CALL = re.compile(
    r"stage=coaching_llm.*?"
    r"finish=(?P<finish>\S+)\s*\|\s*"
    r"latency_ms=(?P<latency>\d+)\s*\|\s*"
    r"cache_read=(?P<read>\d+)\s*\|\s*"
    r"cache_write=(?P<write>\d+)\s*\|\s*"
    r"input_tok=(?P<input>\d+)"
    # Optional group: emitted only since the second breakpoint landed. A log from
    # before it must still audit — just without per-block attribution.
    #
    # `.*` to end of record, NOT `\S+`: rich hard-wraps mid-token and `unwrap()`
    # rejoins with a space, so a real line arrives as "core:16a123b7,tai l:90a4a5df".
    # `\S+` would match "core:16a123b7,tai", silently drop the tail hash, and leave
    # attribution reporting core-only moves forever. prefix_hash is the last field
    # on the line, so taking the remainder and stripping whitespace is exact —
    # the payload contains no legitimate spaces.
    # Deliberately unanchored and loose: `unwrap()` can rejoin a foreign fragment
    # (a bare timestamped line that carries no level token) onto the end of this
    # record, so anchoring with `$` drops the whole call. `_split_hashes` does the
    # real extraction — it pulls label:hash pairs out and ignores everything else.
    r"(?:\s*\|\s*prefix_hash=(?P<hashes>.*))?"
)
_ASSEMBLY = re.compile(
    r"stage=prompt_assembly \| handler=(?P<handler>\S+) \| chars=(?P<chars>\d+) \| "
    r"has_taste_identity=(?P<ti>\w+)"
)
_SESSION = re.compile(r"Initialized MiraController for user \S+ session \w+")
# One cached block's label + digest, e.g. "core:16a123b7". 8 hex chars is what
# persona_client._PREFIX_HASH_CHARS emits; the leading letter keeps a clock
# fragment like "14:22:31" from being read as a label.
_HASH_PAIR = re.compile(r"([A-Za-z]\w*):([0-9a-f]{8})")


def unwrap(path: Path) -> list[str]:
    """Rejoin rich's hard-wrapped log records into one line each."""
    records: list[str] = []
    for raw in path.read_text(errors="replace").splitlines():
        line = _SRC_SUFFIX.sub("", raw)
        m = _LEVEL.search(line)
        if m:
            records.append(line[m.end() :].strip())
        elif records:
            records[-1] += " " + line.strip()
    return records


def _split_hashes(raw: str | None) -> dict[str, str]:
    """`core:1a2b3c4d,tail:5e6f7a8b` -> {"core": "1a2b3c4d", "tail": "5e6f7a8b"}.

    Two hazards, both seen in real arc logs:
      - rich hard-wraps mid-token and `unwrap()` rejoins with a space, so the
        payload arrives as "core:16a123b7,tai l:d3b082be". Strip whitespace first.
      - a foreign fragment can be rejoined after the payload. So this MATCHES
        label:hash pairs rather than splitting the remainder — anything that is
        not `<word>:<8 hex>` is ignored instead of corrupting a hash.
    """
    if not raw:
        return {}
    return dict(_HASH_PAIR.findall(re.sub(r"\s+", "", raw)))


def _moved_blocks(row: dict, prev: dict) -> list[str]:
    """Which cached blocks were rebuilt between two calls.

    With one breakpoint, "a write happened" was the whole story and the cause had
    to be inferred from token deltas. With two, the hashes say which half moved —
    `tail` is the cheap 28% rewrite the breakpoint exists to produce; `core` is
    the expensive one and means something invalidated the stable half.
    """
    if not row.get("hashes") or not prev.get("hashes"):
        return []
    return [k for k, v in row["hashes"].items() if prev["hashes"].get(k, v) != v]


def parse(path: Path) -> list[dict]:
    """One row per coaching call, carrying the assembly signals that preceded it."""
    rows: list[dict] = []
    session = 0
    pending: dict = {}

    for rec in unwrap(path):
        flat = re.sub(r"\s+", " ", rec)
        if _SESSION.search(flat):
            session += 1
            continue
        if a := _ASSEMBLY.search(flat):
            pending = {
                "handler": a["handler"],
                "chars": int(a["chars"]),
                "ti": a["ti"] == "True",
            }
            continue
        if c := _CALL.search(flat):
            rows.append(
                {
                    "session": session,
                    "read": int(c["read"]),
                    "write": int(c["write"]),
                    "input": int(c["input"]),
                    "latency_ms": int(c["latency"]),
                    "hashes": _split_hashes(c["hashes"]),
                    **pending,
                }
            )
            pending = {}
    return rows


def _median(xs: list[int]) -> int:
    return sorted(xs)[len(xs) // 2] if xs else 0


def economics(rows: list[dict]) -> None:
    hits = [r for r in rows if r["read"] and not r["write"]]
    writes = [r for r in rows if r["write"]]
    sessions = max((r["session"] for r in rows), default=0)

    print("== ECONOMICS ==")
    print(f"coaching calls : {len(rows)} across {sessions} sessions")
    print(f"  cache hits   : {len(hits)}")
    print(f"  cache WRITES : {len(writes)}  ({len(writes) / len(rows):.0%} miss rate)")

    written = sum(r["write"] for r in writes)
    read = sum(r["read"] for r in rows)
    uncached = sum(r["input"] for r in rows)

    # Only the FIRST write is unavoidable — every later one re-pays for a prefix
    # that was meant to stay cached.
    avoidable = sum(r["write"] for r in writes[1:])

    actual = written * WRITE_PER_TOK + read * READ_PER_TOK + uncached * IN_PER_TOK
    ideal = (written - avoidable) * WRITE_PER_TOK + (read + avoidable) * READ_PER_TOK + uncached * IN_PER_TOK

    print()
    print(f"  written to cache : {written:>9,} tok   ${written * WRITE_PER_TOK:.4f}")
    print(f"  read from cache  : {read:>9,} tok   ${read * READ_PER_TOK:.4f}")
    print(f"  billed uncached  : {uncached:>9,} tok   ${uncached * IN_PER_TOK:.4f}")
    print(f"  {'':<17}   {'':>9}       ${actual:.4f}  total input")
    print()
    print(f"  avoidable rewrites : {avoidable:,} tok")
    print(
        f"  THRASH TAX         : ${actual - ideal:.4f} "
        f"({(actual - ideal) / actual:.0%} of input spend, "
        f"${(actual - ideal) / sessions:.4f}/session)"
    )

    if hits and writes:
        hm, wm = _median([r["latency_ms"] for r in hits]), _median([r["latency_ms"] for r in writes])
        print()
        print(f"  latency, hit turns   : median {hm} ms (n={len(hits)})")
        print(f"  latency, write turns : median {wm} ms (n={len(writes)})")
        print(
            f"  delta                : {wm - hm:+d} ms  "
            f"{'(no measurable penalty — output-length variance dominates)' if wm <= hm else ''}"
        )


def attribution(rows: list[dict]) -> None:
    print()
    print("== ATTRIBUTION ==")
    print("A WRITE next to a flipped signal is attributable to that flip. A WRITE with no")
    print("flipped signal means the cause is substituted CONTENT inside the cached block")
    print("(taste_identity anchor/phrasing, the shown-products stash) — not a presence gate.")
    print()
    print(f"{'#':>3} {'sess':>4} {'read':>6} {'write':>6} {'Δprefix':>8} ti  handler")
    print("-" * 96)

    prev = None
    for i, r in enumerate(rows, 1):
        prefix = r["read"] or r["write"]
        delta = ""
        note = ""
        if prev:
            prev_prefix = prev["read"] or prev["write"]
            if prefix and prev_prefix and prefix != prev_prefix:
                delta = f"{prefix - prev_prefix:+d}"
            if r["write"]:
                bits = []
                if r.get("ti") != prev.get("ti"):
                    bits.append(f"taste_identity {prev.get('ti')}->{r.get('ti')}")
                if r.get("handler") != prev.get("handler"):
                    bits.append(f"handler ->{r.get('handler')}")
                if r["session"] != prev["session"]:
                    bits.append("new session")
                # Self-attributing since the prefix-hash instrument landed: the
                # block name comes off the log line instead of being inferred.
                if moved := _moved_blocks(r, prev):
                    bits.insert(0, f"{'+'.join(moved)} block rebuilt")
                note = "  <- " + ("; ".join(bits) if bits else "NO gate flip (prefix content changed)")
        kind = "WRITE" if r["write"] else "hit"
        print(
            f"{i:>3} {r['session']:>4} {r['read']:>6} {r['write']:>6} {delta:>8} "
            f"{str(r.get('ti'))[:1]}  {r.get('handler', '?'):<18}{kind}{note}"
        )
        prev = r


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(f"usage: {Path(sys.argv[0]).name} <driven-arc.log>")
    rows = parse(Path(sys.argv[1]))
    if not rows:
        sys.exit("no [PIPELINE] stage=coaching_llm lines found — is this a driven-arc log?")
    economics(rows)
    attribution(rows)


if __name__ == "__main__":
    main()
