"""Parser tests for scripts/latency_report.py.

WHY THIS FILE EXISTS. The tool's entire value is the four regexes, and their failure mode is
SILENT: a line that stops matching does not error, it shrinks `n` while the report still looks
like clean data. That is exactly the failure the tool's own docstring warns about, so the
regexes need tests more than the arithmetic does.

Every log line below is a real shape, copied from the emitting call site — not invented:
  [LATENCY] stage=turn        frontend/src/hooks/useHumeEVI.ts
  [PIPELINE] stage=summary    controller/mira_controller.py
  [PIPELINE] stage=coaching_llm  services/llm/persona_client.py
  [PIPELINE] stage=intent_classify  controller/intent_classifier.py

Run:  cd backend && pytest tests/test_latency_report.py -q
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))


def _module():
    """Load the script by path — `scripts/` has no __init__ and this keeps the test honest
    about what it is testing (the file that ships), not a re-import of something else."""
    path = Path(__file__).parent.parent / "scripts" / "latency_report.py"
    spec = importlib.util.spec_from_file_location("latency_report", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_FRONTEND = "[LATENCY] stage=turn | ttfa_ms=2564 | to_text_ms=2540 | text_to_audio_ms=24"
_SUMMARY = (
    "[PIPELINE] stage=summary | session=s1 | user=u1 | intent=fashion_question | "
    "memory_loaded=True | knowledge_entries=3 | enrichment_available=False | "
    "enrichment_injected=False | coaching_latency_ms=2080 | total_latency_ms=3627"
)
_COACHING = (
    "[PIPELINE] stage=coaching_llm | task=persona_response | provider=anthropic | "
    "model=claude-sonnet-4-6 | resp_chars=120 | prompt_chars=core:72494,tail:29885,session:3576,"
    "total:105955 | finish=end_turn | latency_ms=2300 | cache_read=18842 | cache_write=9134 | "
    "input_tok=1200 | prefix_hash=core:16a123b7,tail:90a4a5df"
)
_INTENT = "[PIPELINE] stage=intent_classify | method=llm | count=1 | latency_ms=949"


def test_parses_the_frontend_turn_clock():
    d = _module().parse([_FRONTEND])

    assert d["ttfa"] == [2564.0]
    assert d["to_text"] == [2540.0]
    assert d["to_audio"] == [24.0]


def test_the_question_mark_sentinel_is_dropped_not_treated_as_a_row():
    """useHumeEVI logs `?` when assistant_message never arrived (an interrupted turn). The row
    must still match — ttfa is real — but the missing halves must not enter the stats. A regex
    that failed to match the row would drop a VALID ttfa and quietly shrink n."""
    d = _module().parse(["[LATENCY] stage=turn | ttfa_ms=3000 | to_text_ms=? | text_to_audio_ms=?"])

    assert d["ttfa"] == [3000.0], "the real number on the row must survive"
    assert d["to_text"] == [] and d["to_audio"] == []


def test_parses_the_backend_summary_including_the_na_coaching_sentinel():
    """`coaching_latency_ms=na` is what a turn with no coaching LLM (a hardcoded greeting) emits."""
    mod = _module()
    d = mod.parse([_SUMMARY, _SUMMARY.replace("coaching_latency_ms=2080", "coaching_latency_ms=na")])

    assert d["total"] == [3627.0, 3627.0], "both turns have a real total"
    assert d["coaching"] == [2080.0], "the `na` turn contributes no coaching sample"
    assert d["intents"] == ["fashion_question", "fashion_question"]


def test_parses_the_coaching_line_with_prompt_chars_and_cache():
    d = _module().parse([_COACHING])

    assert d["llm"] == [2300.0]
    assert d["cache"] == [(18842, 9134)]
    assert d["chars"] == ["core:72494,tail:29885,session:3576,total:105955"]


def test_the_coaching_line_still_parses_without_the_newer_fields():
    """A log from before the prompt_chars / cache instruments must still summarise, minus columns.
    Both groups are optional in the regex precisely so old arcs stay readable."""
    old = "[PIPELINE] stage=coaching_llm | task=persona_response | resp_chars=90 | finish=end_turn | latency_ms=1800"
    d = _module().parse([old])

    assert d["llm"] == [1800.0]
    assert d["chars"] == [] and d["cache"] == []


def test_counts_the_intent_fast_paths():
    mod = _module()
    d = mod.parse([_INTENT, _INTENT.replace("method=llm", "method=regex_fast_path")])

    assert d["methods"] == ["llm", "regex_fast_path"]


def test_p90_does_not_interpolate_on_a_small_sample():
    """With n<10 the p90 IS the max. Honest at that sample size; an interpolated value would
    imply more data than four turns provide."""
    st = _module()._stats([100.0, 200.0, 300.0, 400.0])

    assert st == {"n": 4, "median": 250.0, "p90": 400.0, "max": 400.0}


def test_a_log_with_neither_family_reports_nothing_rather_than_crashing(capsys):
    """Pointing it at the wrong file must say so, not traceback."""
    mod = _module()
    mod.report(mod.parse(["some unrelated log line", ""]))
    out = capsys.readouterr().out

    assert "no [LATENCY] stage=turn lines" in out
    assert "No recognisable lines" in out
