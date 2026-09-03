import assert from "node:assert/strict";
import test from "node:test";

import {
  buildProgressSequence,
  CHAT_PROGRESS_STAGES,
  VOICE_IMAGE_PROGRESS_STAGES,
} from "../src/components/chat/progressStages.ts";

test("each request can choose a different phrase without changing the honest phase order", () => {
  const first = buildProgressSequence(CHAT_PROGRESS_STAGES, () => 0);
  const last = buildProgressSequence(CHAT_PROGRESS_STAGES, () => 0.999);

  assert.deepEqual(
    first.map((stage) => stage.afterMs),
    last.map((stage) => stage.afterMs),
  );
  assert.notDeepEqual(
    first.map((stage) => stage.text),
    last.map((stage) => stage.text),
  );
});

test("the general and image waits both have broad phrase selections", () => {
  assert.ok(
    CHAT_PROGRESS_STAGES.every((stage) => Array.isArray(stage.text) && stage.text.length >= 5),
  );
  assert.ok(Array.isArray(VOICE_IMAGE_PROGRESS_STAGES[0]?.text));
  assert.ok(VOICE_IMAGE_PROGRESS_STAGES[0].text.length >= 4);
});

test("a phase does not repeat the phrase it used on the previous request", () => {
  const previous = buildProgressSequence(CHAT_PROGRESS_STAGES, () => 0);
  const next = buildProgressSequence(CHAT_PROGRESS_STAGES, () => 0, previous);

  for (let index = 0; index < previous.length; index++) {
    assert.notEqual(next[index]?.text, previous[index]?.text);
  }
});
