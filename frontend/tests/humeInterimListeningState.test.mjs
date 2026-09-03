import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const humeHook = readFileSync(new URL("../src/hooks/useHumeEVI.ts", import.meta.url), "utf8");

test("interim Hume transcripts remain listening until the final transcript", () => {
  const userMessageCase = humeHook.match(
    /case "user_message": \{(?<body>[\s\S]*?)case "assistant_message":/,
  )?.groups?.body;

  assert.ok(userMessageCase, "user_message handler must exist");

  const interimGuard = userMessageCase.indexOf("if (message.interim === true) {");
  const listeningState = userMessageCase.indexOf('setAgentState("listening")', interimGuard);
  const interimBreak = userMessageCase.indexOf("break;", listeningState);
  const thinkingState = userMessageCase.indexOf('setAgentState("thinking")', interimBreak);

  assert.ok(interimGuard >= 0, "interim transcripts must be handled separately");
  assert.ok(listeningState > interimGuard, "interim transcripts must retain the listening UI");
  assert.ok(interimBreak > listeningState, "interim transcripts must stop before final-turn work");
  assert.ok(thinkingState > interimBreak, "thinking must begin only after the interim guard exits");
});
