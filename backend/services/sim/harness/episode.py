"""Episode — one synthetic user, end to end (plan §2.1).

Fixed order (the ordering constraint that makes the loop work, §2.3): reset -> seed -> ingest ALL
images -> converse -> feed -> grade -> reset. Capture MUST finish before the first `send_message`
because the controller pool loads wardrobe at controller creation; reset+seed invalidate the pool,
so the first turn builds a controller AFTER capture wrote the seen rows.

Every external is an INJECTED seam so the whole episode runs OFFLINE with fakes (the exit criterion
for Steps 1-6): lifecycle (`reset_fn`/`seed_fn`/`send_fn` = the eura_mcp tools), capture
(`capture_deps` = segmenter/embed/fetch/insert), feed (`profile_reader` + `build_feed_fn` =
`update_profile_from_images` + `build_blended_feed`), and the two grader completers. The live smoke
wires the real ones (`build_live_episode`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from services.closet.profile import update_profile_from_images
from services.sim.harness.capture import CaptureSession, capture_summary
from services.sim.harness.capture_grader import grade_capture
from services.sim.harness.coaching_grader import TurnRecord, grade_coaching
from services.sim.harness.feed_grader import grade_feed
from services.sim.harness.user_sim import Beat, UserSim, default_beats


@dataclass
class Episode:
    """One graded episode. Seams default to None where a live default exists (resolve_uuid)."""

    persona: Any
    # lifecycle (slug-based — the eura_mcp tools resolve slug -> uuid internally)
    reset_fn: Callable[[str], Any]
    seed_fn: Callable[..., Any]
    send_fn: Callable[..., Awaitable[dict]]
    # capture (uuid-scoped; the closet write path)
    capture_deps: dict[str, Any]
    sourced_images: list[Any]
    # feed
    profile_reader: Any
    build_feed_fn: Callable[..., Awaitable[dict]]
    looks: list[Any] | None = None
    feed_kwargs: dict[str, Any] = field(default_factory=dict)
    # grading + roleplay
    user_completer: Any = None
    coaching_completer: Any = None
    with_judge: bool = False
    provisional_capture: bool = True
    beats: list[Beat] | None = None
    resolve_uuid: Callable[[str], str] | None = None
    max_items: int = 5

    def _uuid(self, slug: str) -> str:
        if self.resolve_uuid is not None:
            return self.resolve_uuid(slug)
        from eura_mcp.profiles import slug_to_uuid  # lazy — pure uuid5, but keep imports cheap

        return slug_to_uuid(slug)

    async def _converse(self, slug: str) -> list[TurnRecord]:
        beats = self.beats or default_beats(self.persona)
        sim = UserSim(self.persona, completer=self.user_completer)
        transcript: list[dict[str, str]] = []
        turns: list[TurnRecord] = []
        for beat in beats:
            user_text = await sim.utterance(beat, transcript)
            diagnostics = await self.send_fn(slug, user_text, camera_result=beat.camera_result, **beat.send_kwargs)
            response = str((diagnostics or {}).get("response", ""))
            transcript.append({"role": "user", "text": user_text})
            transcript.append({"role": "eura", "text": response})
            turns.append(
                TurnRecord(
                    kind=beat.kind,
                    user_text=user_text,
                    response=response,
                    diagnostics=diagnostics or {},
                    probe=beat.probe,
                    target_item=beat.target_item,
                    shop_beat=beat.shop_beat,
                )
            )
        return turns

    async def run(self) -> dict[str, Any]:
        persona = self.persona
        slug = persona.slug
        user_uuid = self._uuid(slug)
        try:
            # 1) reset -> 2) seed (bare users row on blank; taste/facts/heard on onboarded)
            self.reset_fn(slug)
            self.seed_fn(slug, **persona.seed_kwargs())

            # 3) capture ALL images (writes source='seen' rows). Instrumented; before any turn.
            capture = CaptureSession(user_id=user_uuid, max_items=self.max_items, **self.capture_deps)
            capture_records = capture.ingest_all(self.sourced_images)

            # 4) converse (fresh controller loads the wardrobe we just wrote)
            turns = await self._converse(slug)

            # 5) feed on demand: pure projection (images=[]) off LIVE DB state, then blend
            profile = update_profile_from_images(user_uuid, [], reader=self.profile_reader)
            feed = await self.build_feed_fn(profile, self.looks, **self.feed_kwargs)

            # 6) grade every stage
            owns_rows = self.profile_reader.read_owns(user_uuid) or []
            capture_grade = grade_capture(capture_records, provisional=self.provisional_capture)
            coaching_grade = await grade_coaching(
                persona, turns, completer=self.coaching_completer, with_judge=self.with_judge
            )
            feed_grade = grade_feed(feed, owns_rows=owns_rows, rejections=persona.rejections)

            return {
                "persona_id": persona.persona_id,
                "slug": slug,
                "variant": persona.variant,
                "occasion": persona.occasion,
                "capture": {
                    "records": [_capture_record_view(r) for r in capture_records],
                    "summary": capture_summary(capture_records),
                    "grade": capture_grade,
                },
                "coaching": {
                    "turns": [_turn_view(t) for t in turns],
                    "grade": coaching_grade,
                },
                "feed": {
                    "profile": {k: v for k, v in profile.items() if k != "_projection"},
                    "projection": profile.get("_projection"),
                    "size": feed.get("size"),
                    "ratio": feed.get("ratio"),
                    "looks_included": feed.get("looks_included"),
                    "grade": feed_grade,
                    "cost": feed.get("standalone_meta"),
                },
                "flags": sorted(
                    set(capture_grade.get("flags", []))
                    | set(coaching_grade.get("flags", []))
                    | set(feed_grade.get("flags", []))
                ),
            }
        finally:
            # teardown always runs — an in-flight failure must not leave test_sim_* residue.
            self.reset_fn(slug)


def _capture_record_view(r: Any) -> dict[str, Any]:
    return {
        "sha": r.sha,
        "origin": r.origin,
        "expected_garments": r.expected_garments,
        "route_hint": r.route_hint,
        "route": r.route,
        "image_type": r.image_type,
        "extracted": r.extracted,
        "inserted": r.inserted,
        "merged": r.merged,
        "crop_detected_delta": r.crop_detected_delta,
        "photo_failed": r.photo_failed,
        "error": r.error,
        "items": [
            {"category": it.category, "subcategory": it.subcategory, "color": it.color, "name": it.name}
            for it in r.items
        ],
        "timing_ms": {"segment": r.segment_ms, "embed": r.embed_ms_total, "total": r.total_ms},
    }


def _turn_view(t: TurnRecord) -> dict[str, Any]:
    d = t.diagnostics or {}
    return {
        "kind": t.kind,
        "probe": t.probe,
        "target_item": t.target_item,
        "user": t.user_text,
        "eura": t.response,
        "intent": d.get("intent"),
        "build_loop": d.get("build_loop"),
        "shop_grade": d.get("shop_grade"),
    }
