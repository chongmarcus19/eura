/**
 * Round 2 (L5): Hume opens every new socket with a silent assistant_end. turnRef survives
 * reconnects on purpose, so the sentinel used to re-report the PREVIOUS chat's turn — id,
 * audio chunks, bytes, interrupted — under the new chat id (prod 2026-09-10: a 4s empty chat
 * logged the prior chat's 21 chunks / 1,986,201 bytes / interrupted). Source-level contract.
 *
 * Run: cd frontend && node --test tests/voiceSentinel.test.mjs
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const humeHook = readFileSync(new URL("../src/hooks/useHumeEVI.ts", import.meta.url), "utf8");

const assistantEnd = humeHook.slice(
  humeHook.indexOf('case "assistant_end":'),
  humeHook.indexOf("const completedTurnId"),
);

test("the sentinel is recognised by no assistant audio since connect", () => {
  assert.match(assistantEnd, /const isSentinel = assistantAudioChunksSinceEndRef\.current === 0;/);
});

test("a sentinel reports no turn and no audio, and says it is a sentinel", () => {
  assert.match(assistantEnd, /turnId: isSentinel \? null : turnRef\.current\?\.id/);
  assert.match(assistantEnd, /audioChunks: isSentinel \? 0 :/);
  assert.match(assistantEnd, /audioBytes: isSentinel \? 0 :/);
  assert.match(assistantEnd, /interrupted: isSentinel \? false :/);
  assert.match(assistantEnd, /sentinel: isSentinel/);
});

test("a new socket starts with no chat id, so the sentinel is not logged under the last chat", () => {
  // connect() covers both paths into a new socket: after disconnect(), and a resume after an
  // idle suspend, which never passes through disconnect().
  const connect = humeHook.slice(humeHook.indexOf("const connect = useCallback"));
  const cleared = connect.indexOf("chatIdRef.current = null;");
  const opened = connect.indexOf("connectionRef.current = {");
  assert.ok(cleared > 0 && opened > cleared, "chatIdRef is cleared at the top of connect()");
});

test("the sentinel is decided before the per-response counter is reset", () => {
  const decided = humeHook.indexOf("const isSentinel");
  const reset = humeHook.indexOf("assistantAudioChunksSinceEndRef.current = 0;", decided);
  assert.ok(decided > 0 && reset > decided);
});
