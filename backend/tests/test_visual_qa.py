"""Offline tests for the visual-QA pipeline (Twilio MMS -> coaching eval -> Sheet row).

Everything runs keyless: Twilio/Google/controller surfaces are injected fakes. The
route is mounted on a bare FastAPI app so importing api.main (DB pool, migrations)
isn't required.
"""

import asyncio
import base64
import hashlib
import hmac
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import visual_qa as visual_qa_route
from services import visual_qa_service

AUTH_TOKEN = "test-auth-token"
WEBHOOK_URL = "https://example.test/api/visual-qa/ingest"
WAHAB = "+15550000001"

# Sheet layout (CD #341d): A-D intake, E-H Call 1, I-R Call 2, S-W founder review.
COL = {name: i for i, name in enumerate(visual_qa_service.SHEET_COLUMNS)}
CALL2_START = COL["Verdict"]
PRE_VERDICT = COL["Pre-Verdict"]


def _sign(url: str, params: dict[str, str], token: str = AUTH_TOKEN) -> str:
    payload = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), payload.encode("utf-8"), hashlib.sha1).digest()).decode()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VISUAL_QA_ENABLED", "true")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", AUTH_TOKEN)
    monkeypatch.setenv("VISUAL_QA_WEBHOOK_URL", WEBHOOK_URL)
    monkeypatch.setenv("VISUAL_QA_FOUNDER_PHONES", f"{WAHAB}:wahab,+15550000002:marcus")
    app = FastAPI()
    app.include_router(visual_qa_route.router)
    return TestClient(app)


def _post(client, params: dict[str, str], signature: str | None = None):
    headers = {"X-Twilio-Signature": signature if signature is not None else _sign(WEBHOOK_URL, params)}
    return client.post("/api/visual-qa/ingest", data=params, headers=headers)


# --------------------------------------------------------------------------- #
# Signature validation
# --------------------------------------------------------------------------- #
class TestSignature:
    def test_valid_signature_accepted(self):
        params = {"From": WAHAB, "NumMedia": "0"}
        assert visual_qa_route.validate_twilio_signature(WEBHOOK_URL, params, _sign(WEBHOOK_URL, params), AUTH_TOKEN)

    def test_tampered_params_rejected(self):
        params = {"From": WAHAB, "NumMedia": "0"}
        sig = _sign(WEBHOOK_URL, params)
        assert not visual_qa_route.validate_twilio_signature(WEBHOOK_URL, {**params, "From": "+1666"}, sig, AUTH_TOKEN)

    def test_missing_signature_or_token_rejected(self):
        params = {"From": WAHAB}
        assert not visual_qa_route.validate_twilio_signature(WEBHOOK_URL, params, "", AUTH_TOKEN)
        assert not visual_qa_route.validate_twilio_signature(WEBHOOK_URL, params, _sign(WEBHOOK_URL, params), "")


# --------------------------------------------------------------------------- #
# Founder phone mapping — normalized both sides (CD #341 go-live note)
# --------------------------------------------------------------------------- #
class TestFounderMapping:
    def test_maps_known_numbers(self, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_FOUNDER_PHONES", "+15551:wahab, +15552:marcus")
        assert visual_qa_service.founder_for("+15551") == "wahab"
        assert visual_qa_service.founder_for("+15552") == "marcus"

    def test_format_mismatch_still_matches(self, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_FOUNDER_PHONES", "+1 (555) 000-0001:wahab")
        assert visual_qa_service.founder_for("+15550000001") == "wahab"
        assert visual_qa_service.founder_for("1-555-000-0001") == "wahab"

    def test_unknown_number_is_none(self, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_FOUNDER_PHONES", "+15551:wahab")
        assert visual_qa_service.founder_for("+19999") is None

    def test_unconfigured_env_is_none(self, monkeypatch):
        monkeypatch.delenv("VISUAL_QA_FOUNDER_PHONES", raising=False)
        assert visual_qa_service.founder_for("+15551") is None

    def test_empty_phone_is_none(self, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_FOUNDER_PHONES", "+15551:wahab")
        assert visual_qa_service.founder_for("") is None


# --------------------------------------------------------------------------- #
# The ingest route
# --------------------------------------------------------------------------- #
class TestIngestRoute:
    def test_disabled_returns_empty_twiml(self, client, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_ENABLED", "false")
        resp = client.post("/api/visual-qa/ingest", data={"From": WAHAB})
        assert resp.status_code == 200
        assert "<Message>" not in resp.text

    def test_bad_signature_is_403(self, client):
        resp = _post(client, {"From": WAHAB, "NumMedia": "1"}, signature="bogus")
        assert resp.status_code == 403

    def test_unknown_sender_dropped_silently(self, client, monkeypatch):
        called = []
        monkeypatch.setattr(visual_qa_service, "process_inbound_mms", lambda **kw: called.append(kw))
        resp = _post(client, {"From": "+19998887777", "NumMedia": "1", "MediaUrl0": "https://t/img"})
        assert resp.status_code == 200
        assert "<Message>" not in resp.text
        assert called == []

    def test_no_media_prompts_for_photo(self, client):
        resp = _post(client, {"From": WAHAB, "NumMedia": "0", "Body": "hello"})
        assert resp.status_code == 200
        assert "No image found" in resp.text

    def test_happy_path_spawns_processing_and_confirms(self, client, monkeypatch):
        calls = []

        def fake_process(**kwargs):
            # Recording happens synchronously at call time — the coroutine handed to
            # create_task may not get scheduled before the response assertion runs.
            calls.append(kwargs)

            async def noop():
                return 1

            return noop()

        monkeypatch.setattr(visual_qa_service, "process_inbound_mms", fake_process)
        params = {
            "From": WAHAB,
            "NumMedia": "2",
            "MediaUrl0": "https://twilio.test/m0",
            "MediaContentType0": "image/jpeg",
            "MediaUrl1": "https://twilio.test/m1",
            "MediaContentType1": "image/png",
            "Body": "streetwear fit for tonight",
        }
        resp = _post(client, params)
        assert resp.status_code == 200
        assert "Eura's looking at" in resp.text
        assert len(calls) == 1
        assert calls[0]["sender"] == "wahab"
        assert calls[0]["body"] == "streetwear fit for tonight"
        assert calls[0]["media"] == [
            ("https://twilio.test/m0", "image/jpeg"),
            ("https://twilio.test/m1", "image/png"),
        ]


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


STRUCTURED_RESULT = {
    "verdict": "almost",
    "what_breaks": "graphic tee undercuts it",
    "fix": "swap for a plain heavyweight pocket tee",
    "execution_score": 7,
    "read_confidence": "high",
    "direction_read": "relaxed workwear",
    "whats_carrying_it": "boot-to-jean interaction",
    "occasion_read": "casual weekend / errands",
    "taste_directions": ["rugged casual", "americana"],
    "proportion_note": "boxy top half over a straight leg",
}


class TestProcessInboundMms:
    def _fakes(
        self,
        rows,
        *,
        eval_result=None,
        structured_result=STRUCTURED_RESULT,
        fail_eval=False,
        fail_structured=False,
        fail_upload=False,
        fail_download=False,
    ):
        seen = {"eval_prompts": [], "structured_prompts": []}

        async def downloader(url):
            if fail_download:
                raise RuntimeError("download boom")
            return b"image-bytes-" + url.encode()

        def uploader(image, filename, mime):
            if fail_upload:
                raise RuntimeError("drive boom")
            return f"https://drive.test/{filename}"

        async def evaluator(image, prompt):
            seen["eval_prompts"].append(prompt)
            if fail_eval:
                raise RuntimeError("eval boom")
            return eval_result or {
                "response": "Clean fit — swap the sneakers for loafers.",
                "score": 7.5,
                "vision_read": "Navy overshirt, white tee.\nStrengths: proportion",
                "intent": "rate_outfit",
                "knowledge_count": 3,
            }

        async def structured(image, question):
            seen["structured_prompts"].append(question)
            if fail_structured:
                raise RuntimeError("structured boom")
            return structured_result

        fakes = {
            "downloader": downloader,
            "uploader": uploader,
            "evaluator": evaluator,
            "structured": structured,
            "appender": rows.append,
            "seeder": lambda: visual_qa_service.QA_USER_ID,
        }
        return fakes, seen

    def test_row_shape_and_content(self):
        rows = []
        fakes, _ = self._fakes(rows)
        written = _run(
            visual_qa_service.process_inbound_mms(
                sender="wahab", media=[("https://t/m0", "image/jpeg")], body="date night", **fakes
            )
        )
        assert written == 1
        (row,) = rows
        assert len(row) == len(visual_qa_service.SHEET_COLUMNS)
        assert row[COL["Sender"]] == "wahab"
        assert row[COL["Image"]].startswith("https://drive.test/")
        assert row[COL["Sender Note"]] == "date night"
        assert row[COL["Score"]] == 7.5
        assert "Navy overshirt" in row[COL["Vision Read"]]
        assert "loafers" in row[COL["Eura's Take"]]
        assert row[COL["Knowledge Fired"]] == "3 entries (intent: rate_outfit)"
        # Call 2 block, in STRUCTURED_EVAL_FIELDS order
        assert row[COL["Verdict"]] == "almost"
        assert row[COL["What Breaks"]] == "graphic tee undercuts it"
        assert row[COL["Fix"]] == "swap for a plain heavyweight pocket tee"
        assert row[COL["Execution Score"]] == 7
        assert row[COL["Read Confidence"]] == "high"
        assert row[COL["Taste Directions"]] == "rugged casual, americana"
        # Founder block: pre-verdict empty (no delimiter), review cells blank
        assert row[PRE_VERDICT:] == ["", "", "", "", ""]

    def test_pre_verdict_split_is_blind(self):
        rows = []
        fakes, seen = self._fakes(rows)
        _run(
            visual_qa_service.process_inbound_mms(
                sender="wahab",
                media=[("https://t/m0", "image/jpeg")],
                body="how's this for a wedding? // no - jacket too long",
                **fakes,
            )
        )
        (row,) = rows
        # Only the utterance reaches both calls and column D; the pre-verdict never does.
        assert seen["eval_prompts"] == ["how's this for a wedding?"]
        assert seen["structured_prompts"] == ["how's this for a wedding?"]
        assert row[COL["Sender Note"]] == "how's this for a wedding?"
        assert row[PRE_VERDICT] == "no - jacket too long"

    def test_pre_verdict_only_body_uses_default_prompt(self):
        rows = []
        fakes, seen = self._fakes(rows)
        _run(
            visual_qa_service.process_inbound_mms(
                sender="wahab", media=[("https://t/m0", "image/jpeg")], body="// looks off to me", **fakes
            )
        )
        assert seen["eval_prompts"] == [visual_qa_service.DEFAULT_PROMPT]
        assert rows[0][COL["Sender Note"]] == ""
        assert rows[0][PRE_VERDICT] == "looks off to me"

    def test_one_row_per_media_item(self):
        rows = []
        fakes, _ = self._fakes(rows)
        media = [("https://t/m0", "image/jpeg"), ("https://t/m1", "image/png")]
        assert _run(visual_qa_service.process_inbound_mms(sender="marcus", media=media, **fakes)) == 2
        assert len(rows) == 2

    def test_eval_failure_still_writes_a_row(self):
        rows = []
        fakes, _ = self._fakes(rows, fail_eval=True)
        written = _run(
            visual_qa_service.process_inbound_mms(sender="wahab", media=[("https://t/m0", "image/jpeg")], **fakes)
        )
        assert written == 1
        assert "pipeline error" in rows[0][COL["Eura's Take"]]
        assert rows[0][COL["Knowledge Fired"]] == "none"

    def test_upload_failure_degrades_to_blank_link(self):
        rows = []
        fakes, _ = self._fakes(rows, fail_upload=True)
        _run(visual_qa_service.process_inbound_mms(sender="wahab", media=[("https://t/m0", "image/jpeg")], **fakes))
        assert rows[0][COL["Image"]] == ""
        assert "loafers" in rows[0][COL["Eura's Take"]]

    def test_download_failure_skips_item(self):
        rows = []
        fakes, _ = self._fakes(rows, fail_download=True)
        written = _run(
            visual_qa_service.process_inbound_mms(sender="wahab", media=[("https://t/m0", "image/jpeg")], **fakes)
        )
        assert written == 0
        assert rows == []

    def test_knowledge_none_renders_none(self):
        rows = []
        result = {"response": "ok", "score": None, "vision_read": "", "intent": None, "knowledge_count": None}
        fakes, _ = self._fakes(rows, eval_result=result)
        _run(visual_qa_service.process_inbound_mms(sender="wahab", media=[("https://t/m0", "image/jpeg")], **fakes))
        assert rows[0][COL["Knowledge Fired"]] == "none"
        assert rows[0][COL["Score"]] == ""

    def test_fired_slugs_win_over_count(self):
        rows = []
        result = {
            "response": "ok",
            "score": 6,
            "vision_read": "",
            "intent": "rate_outfit",
            "knowledge_count": 2,
            "knowledge_fired": ["denim_on_denim", "boot_jean_break"],
        }
        fakes, _ = self._fakes(rows, eval_result=result)
        _run(visual_qa_service.process_inbound_mms(sender="wahab", media=[("https://t/m0", "image/jpeg")], **fakes))
        assert rows[0][COL["Knowledge Fired"]] == "denim_on_denim, boot_jean_break (intent: rate_outfit)"

    def test_structured_failure_degrades_to_blank_columns(self):
        rows = []
        fakes, _ = self._fakes(rows, fail_structured=True)
        written = _run(
            visual_qa_service.process_inbound_mms(sender="wahab", media=[("https://t/m0", "image/jpeg")], **fakes)
        )
        assert written == 1
        assert len(rows[0]) == len(visual_qa_service.SHEET_COLUMNS)
        assert rows[0][CALL2_START:PRE_VERDICT] == [""] * len(visual_qa_service.STRUCTURED_EVAL_FIELDS)
        assert "loafers" in rows[0][COL["Eura's Take"]]  # Call 1 result survives

    def test_structured_none_degrades_to_blank_columns(self):
        rows = []
        fakes, _ = self._fakes(rows, structured_result=None)
        _run(visual_qa_service.process_inbound_mms(sender="wahab", media=[("https://t/m0", "image/jpeg")], **fakes))
        assert rows[0][CALL2_START:PRE_VERDICT] == [""] * len(visual_qa_service.STRUCTURED_EVAL_FIELDS)


# --------------------------------------------------------------------------- #
# Evaluation wiring — fresh controller, prod frame path, one turn
# --------------------------------------------------------------------------- #
class FakeController:
    def __init__(self, user_id, session_id, modality):
        self.user_id = user_id
        self.session_id = session_id
        self.modality = modality
        self.fsm_initialized = False
        self.frames = []
        self._pipeline_metrics = {"intent": "rate_outfit", "knowledge_entries": 2}

    def init_fsm(self):
        self.fsm_initialized = True

    async def process_user_request(self, user_input, return_full_result=False, cv_context=None):
        self.last_input = user_input
        # Simulate the knowledge selector's note into the open turn record — the
        # exact mechanism evaluate_photo reads knowledge_fired from.
        from services.observability import turn_record

        turn_record.note(knowledge_selected=["denim_on_denim", "boot_jean_break"])
        return {
            "response": "Solid — roll the cuffs.",
            "data": {"score": 8, "reasoning": "Good drape", "strengths": ["fit"], "improvements": ["cuff"]},
        }


class TestEvaluatePhoto:
    def _factory(self, made):
        def factory(user_id, session_id, modality):
            c = FakeController(user_id, session_id, modality)
            made.append(c)
            return c

        return factory

    def _receiver(self, controller, frame, log_tag=""):
        controller.frames.append(frame)
        return True

    def test_uses_prod_frame_path_and_qa_user(self):
        made = []
        out = _run(
            visual_qa_service.evaluate_photo(
                b"img", "How does this look?", controller_factory=self._factory(made), frame_receiver=self._receiver
            )
        )
        (c,) = made
        assert c.user_id == visual_qa_service.QA_USER_ID
        assert c.modality == "voice"
        assert c.fsm_initialized
        assert c.frames == [b"img"]
        assert out["score"] == 8
        assert "Good drape" in out["vision_read"]
        assert "Strengths: fit" in out["vision_read"]
        assert out["intent"] == "rate_outfit"
        assert out["knowledge_count"] == 2
        assert out["knowledge_fired"] == ["denim_on_denim", "boot_jean_break"]
        assert out["response"] == "Solid — roll the cuffs."

    def test_fresh_session_per_photo(self):
        made = []
        factory, receiver = self._factory(made), self._receiver
        _run(visual_qa_service.evaluate_photo(b"a", controller_factory=factory, frame_receiver=receiver))
        _run(visual_qa_service.evaluate_photo(b"b", controller_factory=factory, frame_receiver=receiver))
        assert len(made) == 2
        assert made[0] is not made[1]
        assert made[0].session_id != made[1].session_id
        assert all(c.session_id.startswith("visual_qa_") for c in made)

    def test_blank_input_falls_back_to_default_prompt(self):
        made = []
        _run(
            visual_qa_service.evaluate_photo(
                b"img", "", controller_factory=self._factory(made), frame_receiver=self._receiver
            )
        )
        assert made[0].last_input == visual_qa_service.DEFAULT_PROMPT


# --------------------------------------------------------------------------- #
# QA-user seeding — idempotent; taste only when founder-authored text exists
# --------------------------------------------------------------------------- #
class FakeCursor:
    def __init__(self):
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


class FakeDb:
    def __init__(self):
        self.cur = FakeCursor()

    def get_connection(self):
        from contextlib import contextmanager

        @contextmanager
        def cm():
            yield FakeConn(self.cur)

        return cm()


FOUNDER_TASTE_JSON = (
    '{"practical": "streetwear proportions on business-casual pieces", '
    '"aspirational": "old money on weekends", '
    '"emotional": "sharp without trying", '
    '"user_phrasing": ["I move between lanes"], '
    '"synthesized_anchor": "Wide-range: old money, streetwear, business casual, and their hybrids"}'
)


class TestEnsureQaUser:
    def test_seed_is_conflict_safe_and_null_guarded(self, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_TASTE_JSON", FOUNDER_TASTE_JSON)
        db = FakeDb()
        user_id = visual_qa_service.ensure_qa_user(db=db)
        assert user_id == visual_qa_service.QA_USER_ID
        sqls = [s for s, _ in db.cur.executed]
        assert any("ON CONFLICT (user_id) DO NOTHING" in s for s in sqls)
        assert any("taste_identity IS NULL" in s for s in sqls)
        assert any("known_facts IS NULL" in s for s in sqls)
        for _, params in db.cur.executed:
            assert visual_qa_service.QA_USER_ID in params

    def test_founder_taste_seeded_with_pinned_confidence(self, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_TASTE_JSON", FOUNDER_TASTE_JSON)
        taste = visual_qa_service.qa_taste()
        assert taste["confidence"] == visual_qa_service.QA_TASTE_CONFIDENCE
        assert taste["practical"] == "streetwear proportions on business-casual pieces"

    def test_no_founder_text_leaves_taste_null(self, monkeypatch):
        # CD #341c: no placeholder ever enters the DB — the founder text must be able
        # to seed cleanly through the NULL-guard whenever it lands.
        monkeypatch.delenv("VISUAL_QA_TASTE_JSON", raising=False)
        assert visual_qa_service.qa_taste() is None
        db = FakeDb()
        visual_qa_service.ensure_qa_user(db=db)
        assert not any("taste_identity" in s for s, _ in db.cur.executed)

    def test_invalid_founder_json_leaves_taste_null(self, monkeypatch):
        monkeypatch.setenv("VISUAL_QA_TASTE_JSON", "{not json")
        assert visual_qa_service.qa_taste() is None

    def test_qa_user_id_is_deterministic_and_test_prefixed(self):
        assert visual_qa_service.QA_USER_SLUG.startswith("test_")
        import uuid

        expected = str(uuid.uuid5(uuid.NAMESPACE_URL, "eura://visual-qa/test_visual_qa"))
        assert expected == visual_qa_service.QA_USER_ID


# --------------------------------------------------------------------------- #
# Call 2 — structured eval (fully independent, CD #341b)
# --------------------------------------------------------------------------- #
class TestStructuredEval:
    def _capture_llm(self, seen, response):
        async def llm_call(prompt, image):
            seen.append((prompt, image))
            return response

        return llm_call

    def test_prompt_carries_question_and_no_knowledge_context(self):
        seen = []
        _run(
            visual_qa_service.structured_eval(
                b"img", "is this okay for a wedding?", llm_call=self._capture_llm(seen, dict(STRUCTURED_RESULT))
            )
        )
        ((prompt, image),) = seen
        assert image == b"img"
        assert 'The wearer asked: "is this okay for a wedding?"' in prompt
        assert "knowledge entries" not in prompt  # full independence — no slug addendum

    def test_prompt_has_fix_escape_hatch_and_body_rule(self):
        seen = []
        _run(visual_qa_service.structured_eval(b"img", llm_call=self._capture_llm(seen, dict(STRUCTURED_RESULT))))
        prompt = seen[0][0]
        assert "Do not invent a change to have something to say" in prompt
        assert "never on the body itself" in prompt

    def test_normalizes_verdict_and_directions(self):
        raw = {**STRUCTURED_RESULT, "verdict": " Almost ", "taste_directions": "old money", "proportion_note": None}
        out = _run(visual_qa_service.structured_eval(b"img", llm_call=self._capture_llm([], raw)))
        assert out["verdict"] == "almost"
        assert out["taste_directions"] == ["old money"]
        assert out["proportion_note"] == ""

    def test_invalid_verdict_blanked(self):
        raw = {**STRUCTURED_RESULT, "verdict": "maybe"}
        out = _run(visual_qa_service.structured_eval(b"img", llm_call=self._capture_llm([], raw)))
        assert out["verdict"] == ""

    def test_execution_score_normalized(self):
        for raw_value, expected in [(7, 7), ("8", 8), (7.5, 7.5), (0, ""), (11, ""), ("high", ""), (None, "")]:
            raw = {**STRUCTURED_RESULT, "execution_score": raw_value}
            out = _run(visual_qa_service.structured_eval(b"img", llm_call=self._capture_llm([], raw)))
            assert out["execution_score"] == expected, f"execution_score={raw_value!r}"

    def test_read_confidence_validated(self):
        for raw_value, expected in [("High", "high"), ("low", "low"), ("certain", ""), (None, "")]:
            raw = {**STRUCTURED_RESULT, "read_confidence": raw_value}
            out = _run(visual_qa_service.structured_eval(b"img", llm_call=self._capture_llm([], raw)))
            assert out["read_confidence"] == expected, f"read_confidence={raw_value!r}"

    def test_missing_key_returns_none(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        assert _run(visual_qa_service.structured_eval(b"img")) is None

    def test_non_dict_llm_result_returns_none(self):
        out = _run(visual_qa_service.structured_eval(b"img", llm_call=self._capture_llm([], "not json")))
        assert out is None


class TestSheetFormulaSafety:
    def test_leading_equals_is_escaped_to_text(self):
        rows = []
        result = {
            "response": "= a formula-looking take",
            "score": 6,
            "vision_read": "=SUM(A1)",
            "intent": "rate_outfit",
            "knowledge_count": 1,
        }
        fakes, _ = TestProcessInboundMms()._fakes(rows, eval_result=result)
        _run(
            visual_qa_service.process_inbound_mms(
                sender="wahab", media=[("https://t/m0", "image/jpeg")], body="=2+2 // =verdict", **fakes
            )
        )
        (row,) = rows
        assert row[COL["Eura's Take"]] == "'= a formula-looking take"
        assert row[COL["Vision Read"]] == "'=SUM(A1)"
        assert row[COL["Sender Note"]] == "'=2+2"
        assert row[PRE_VERDICT] == "'=verdict"
        assert row[COL["Score"]] == 6  # non-strings untouched


class TestRouteToServiceIntegration:
    def test_webhook_drives_default_pipeline_to_a_sheet_row(self, client, monkeypatch):
        """End-to-end through the REAL process_inbound_mms with only the external
        surfaces (Twilio download / S3 / Sheets / controller / LLM / DB seed)
        monkeypatched at module level — exercises the route's default-seam wiring
        and the background task actually completing."""
        rows = []
        steps = []

        async def fake_download(url):
            steps.append(("download", url))
            return b"jpeg-bytes"

        async def fake_evaluate(image, prompt):
            steps.append(("evaluate", prompt))
            return {
                "response": "Solid.",
                "score": 8,
                "vision_read": "read",
                "intent": "rate_outfit",
                "knowledge_count": 1,
                "knowledge_fired": ["denim_on_denim"],
            }

        async def fake_structured(image, question):
            steps.append(("structured", question))
            return dict(STRUCTURED_RESULT)

        monkeypatch.setattr(visual_qa_service, "download_twilio_media", fake_download)
        monkeypatch.setattr(visual_qa_service, "upload_qa_image", lambda img, name, mime: "https://drive.test/x")
        monkeypatch.setattr(visual_qa_service, "evaluate_photo", fake_evaluate)
        monkeypatch.setattr(visual_qa_service, "structured_eval", fake_structured)
        monkeypatch.setattr(visual_qa_service, "ensure_qa_user", lambda: visual_qa_service.QA_USER_ID)
        monkeypatch.setattr(visual_qa_service, "append_qa_row", rows.append)

        params = {
            "From": WAHAB,
            "NumMedia": "1",
            "MediaUrl0": "https://twilio.test/m0",
            "MediaContentType0": "image/jpeg",
            "Body": "office fit? // yes",
        }
        # Context-manager use keeps one portal (and its event loop) alive past the
        # response — a bare request tears the loop down and can destroy the
        # fire-and-forget task before it runs. Poll from this thread; never await
        # a foreign loop's task.
        import time

        with client:
            resp = _post(client, params)
            assert resp.status_code == 200
            assert "Eura's looking at it now" in resp.text

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and (visual_qa_route._bg_tasks or not rows):
                time.sleep(0.02)

        assert ("download", "https://twilio.test/m0") in steps
        assert ("evaluate", "office fit?") in steps
        assert ("structured", "office fit?") in steps
        (row,) = rows
        assert len(row) == len(visual_qa_service.SHEET_COLUMNS)
        assert row[COL["Sender"]] == "wahab"
        assert row[COL["Knowledge Fired"]] == "denim_on_denim (intent: rate_outfit)"
        assert row[COL["Verdict"]] == "almost"
        assert row[PRE_VERDICT] == "yes"


class TestUploadQaImage:
    def test_unconfigured_oauth_returns_blank(self, monkeypatch):
        for var in ("GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("VISUAL_QA_DRIVE_FOLDER_ID", "folder123")
        assert visual_qa_service.upload_qa_image(b"img", "f.jpg", "image/jpeg") == ""

    def test_missing_folder_returns_blank(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid")
        monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "sec")
        monkeypatch.setenv("GOOGLE_OAUTH_REFRESH_TOKEN", "tok")
        monkeypatch.delenv("VISUAL_QA_DRIVE_FOLDER_ID", raising=False)
        assert visual_qa_service.upload_qa_image(b"img", "f.jpg", "image/jpeg") == ""


class TestCompressImage:
    def test_non_image_bytes_pass_through_untouched(self):
        out, mime = visual_qa_service._compress_image(b"not-an-image", "image/jpeg")
        assert out == b"not-an-image"
        assert mime == "image/jpeg"

    def test_small_image_passes_through(self):
        from io import BytesIO

        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (400, 300), "navy").save(buf, format="JPEG")
        original = buf.getvalue()
        out, _mime = visual_qa_service._compress_image(original, "image/jpeg")
        assert out == original

    def test_oversize_image_is_downscaled_to_jpeg(self):
        from io import BytesIO

        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (4000, 3000), "navy").save(buf, format="PNG")
        original = buf.getvalue()
        out, mime = visual_qa_service._compress_image(original, "image/png")
        assert mime == "image/jpeg"
        assert len(out) < len(original)
        assert max(Image.open(BytesIO(out)).size) <= 1600


class TestSeedEmailConflict:
    def test_stale_email_row_logs_and_degrades(self, monkeypatch, caplog):
        import psycopg2.errors

        class ConflictCursor(FakeCursor):
            def execute(self, sql, params=None):
                super().execute(sql, params)
                if "INSERT INTO users" in sql:
                    raise psycopg2.errors.UniqueViolation("duplicate key value violates users_email_key")

        class ConflictDb(FakeDb):
            def __init__(self):
                self.cur = ConflictCursor()

        monkeypatch.setenv("VISUAL_QA_TASTE_JSON", FOUNDER_TASTE_JSON)
        import logging as _logging

        with caplog.at_level(_logging.ERROR):
            user_id = visual_qa_service.ensure_qa_user(db=ConflictDb())
        assert user_id == visual_qa_service.QA_USER_ID
        assert any("STALE users row" in r.message for r in caplog.records)
        assert any("DELETE FROM users" in r.getMessage() for r in caplog.records)
