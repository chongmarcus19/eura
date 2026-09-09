import assert from "node:assert/strict";
import test from "node:test";

import { pmfSurveySeenKey, shouldPresentPmfSurvey } from "../src/components/pmf/pmfEligibility.ts";

/**
 * The survey is asked ONCE for the life of an account, which makes the two directions
 * asymmetric: a wrongly-shown prompt spends the only chance we get, while a wrongly-
 * withheld one is shown at the next hang-up. Most of these tests are therefore about
 * what must NOT present.
 */

const ready = {
  serverEligible: true,
  seenLocally: false,
  sessionActive: false,
  hasUser: true,
};

test("presents when every gate agrees", () => {
  assert.equal(shouldPresentPmfSurvey(ready), true);
});

test("never mid-conversation", () => {
  // The concession to board #223: this interrupts at a boundary or not at all.
  assert.equal(shouldPresentPmfSurvey({ ...ready, sessionActive: true }), false);
});

test("the server's no is final", () => {
  assert.equal(shouldPresentPmfSurvey({ ...ready, serverEligible: false }), false);
});

test("an undecided server withholds", () => {
  // null is "the eligibility call has not come back", not "go ahead".
  assert.equal(shouldPresentPmfSurvey({ ...ready, serverEligible: null }), false);
});

test("a device that has already shown it withholds", () => {
  assert.equal(shouldPresentPmfSurvey({ ...ready, seenLocally: true }), false);
});

test("storage still loading withholds", () => {
  // Presenting on an unread AsyncStorage would ask twice on every cold start.
  assert.equal(shouldPresentPmfSurvey({ ...ready, seenLocally: null }), false);
});

test("no signed-in user withholds", () => {
  assert.equal(shouldPresentPmfSurvey({ ...ready, hasUser: false }), false);
});

test("every unknown-or-negative combination withholds", () => {
  // Exhaustive rather than illustrative: exactly one of the 24 states may present.
  let presented = 0;
  for (const serverEligible of [true, false, null]) {
    for (const seenLocally of [true, false, null]) {
      for (const sessionActive of [true, false]) {
        for (const hasUser of [true, false]) {
          if (shouldPresentPmfSurvey({ serverEligible, seenLocally, sessionActive, hasUser })) {
            presented += 1;
          }
        }
      }
    }
  }
  assert.equal(presented, 1);
});

test("the seen key is scoped per user", () => {
  // Two accounts on one device each get their own ask — MartScreen's martIntroSeen rule.
  assert.equal(pmfSurveySeenKey("abc"), "pmfSurveySeen:abc");
  assert.notEqual(pmfSurveySeenKey("abc"), pmfSurveySeenKey("def"));
});
