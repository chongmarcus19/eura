"""The whole loop, keyless + offline: reset -> seed -> capture -> converse -> feed -> grade -> reset.

This is the Steps 1-6 exit criterion in miniature — a graded episode with EVERY external faked, and
the runner batch + digest on top.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

from sim_fakes import FakeCloset, FakeReader, fake_build_feed, make_lifecycle, make_send_fn, photo_bytes

from eura_mcp.profiles import slug_to_uuid
from services.sim.harness.episode import Episode
from services.sim.harness.personas import build_sim_persona
from services.sim.harness.runner import digest, render_report, run_batch, write_episode_log
from services.sim.harness.sourcer import SourcedImage


def _sourced_from_manifest(persona):
    """One scripted photo per manifest garment, distinct orthogonal embeddings so nothing merges."""
    out = []
    for i, m in enumerate(persona.manifest):
        tokens = m.garment.split()
        color = tokens[0] if len(tokens) > 1 else None
        noun = tokens[-1]
        emb = [0.0] * len(persona.manifest)
        emb[i] = 1.0
        out.append(
            SourcedImage(
                sha=f"s{i}",
                image_bytes=photo_bytes(
                    [
                        {
                            "category": noun,
                            "subcategory": noun,
                            "color": color,
                            "description": m.garment,
                            "embedding": emb,
                        }
                    ]
                ),
                expected_garments=[m.garment],
                route_hint=m.route_hint,
                persona_id=persona.persona_id,
                origin=f"test:{m.garment}",
            )
        )
    return out


def _build_episode(persona, *, mode="good"):
    closet = FakeCloset()
    reader = FakeReader(closet)
    reset_fn, seed_fn = make_lifecycle(closet, reader)
    return closet, Episode(
        persona=persona,
        reset_fn=reset_fn,
        seed_fn=seed_fn,
        send_fn=make_send_fn(persona, closet, reader, mode=mode),
        capture_deps=closet.capture_deps(),
        sourced_images=_sourced_from_manifest(persona),
        profile_reader=reader,
        build_feed_fn=fake_build_feed,
        with_judge=False,
        resolve_uuid=slug_to_uuid,
    )


def test_offline_episode_runs_end_to_end_and_grades_every_stage():
    persona = build_sim_persona("marcus")
    closet, ep = _build_episode(persona, mode="good")
    result = asyncio.run(ep.run())

    # every stage graded
    assert result["capture"]["grade"]["aggregate"]["overall"] is not None
    assert result["coaching"]["grade"]["aggregate"]["overall"] is not None
    assert result["feed"]["grade"]["aggregate"]["overall"] is not None

    # capture wrote seen rows (before teardown)
    assert result["capture"]["summary"]["inserted"] == len(persona.manifest)
    # the feed projection saw the captured owns
    assert result["feed"]["profile"]["owns"]
    assert result["feed"]["profile"]["taste_identity"] == persona.taste_identity

    # good transcript -> tier phrasing perfect
    tier = next(a for a in result["coaching"]["grade"]["axes"] if a["name"] == "tier_phrasing")
    assert tier["score"] == 1.0

    # teardown cleared the test_sim_* rows (no residue)
    assert slug_to_uuid(persona.slug) not in closet.rows or closet.rows[slug_to_uuid(persona.slug)] == []


def test_offline_episode_bad_mode_lowers_coaching_grade():
    persona = build_sim_persona("marcus")
    _closet_g, ep_g = _build_episode(persona, mode="good")
    _closet_b, ep_b = _build_episode(persona, mode="bad")
    good = asyncio.run(ep_g.run())
    bad = asyncio.run(ep_b.run())
    assert bad["coaching"]["grade"]["aggregate"]["overall"] < good["coaching"]["grade"]["aggregate"]["overall"]


def test_blank_episode_grades_elicitation_and_empty_taste():
    persona = build_sim_persona("theo").as_blank()
    _closet, ep = _build_episode(persona, mode="good")
    result = asyncio.run(ep.run())
    assert result["variant"] == "blank"
    assert result["feed"]["profile"]["taste_identity"] == ""  # nothing seeded -> she must elicit
    elic = next(a for a in result["coaching"]["grade"]["axes"] if a["name"] == "elicitation")
    assert elic["applicable"]


def test_teardown_runs_even_when_a_stage_raises():
    persona = build_sim_persona("cole")
    closet, ep = _build_episode(persona, mode="good")

    async def boom(*a, **k):
        raise RuntimeError("send exploded")

    ep.send_fn = boom
    seeded_uuid = slug_to_uuid(persona.slug)
    with contextlib.suppress(RuntimeError):
        asyncio.run(ep.run())
    # finally-block reset still cleaned up the captured rows
    assert closet.rows.get(seeded_uuid, []) == []


def test_runner_batch_digest_and_log(tmp_path):
    personas = [build_sim_persona("marcus"), build_sim_persona("dev").as_blank()]
    episodes = [_build_episode(p, mode="good")[1] for p in personas]
    results = asyncio.run(run_batch(episodes))
    assert len(results) == 2 and all(not r.get("error") for r in results)

    dig = digest(results)
    assert dig["ok"] == 2
    assert dig["means_onboarded"]["coaching"] is not None
    assert dig["means_blank"]["coaching"] is not None
    assert "closet_awareness_rate" in dig

    log = write_episode_log(results, tmp_path / "round.jsonl")
    lines = [json.loads(x) for x in Path(log).read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    report = render_report(results, dig, title="test round")
    assert "Sim harness" not in report  # uses our title
    assert "Closet-awareness rate" in report


def test_runner_records_episode_error_without_sinking_batch():
    persona = build_sim_persona("marcus")
    _closet, ep = _build_episode(persona, mode="good")

    async def broken_run():
        raise RuntimeError("kaboom")

    ep.run = broken_run  # type: ignore[method-assign]
    results = asyncio.run(run_batch([ep]))
    assert results[0]["error"].endswith("kaboom")
