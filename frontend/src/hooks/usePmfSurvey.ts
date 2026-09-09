/**
 * Decides when the PMF survey is presented, and remembers that it was.
 *
 * SPLIT FROM THE COMPONENT because the decision is the part worth testing and the part
 * that is easy to get wrong; `shouldPresentPmfSurvey` in components/pmf/pmfEligibility.ts
 * is a pure function with its own suite. This hook is the wiring around it: read the
 * server's verdict, read the device's memory, and present on the one moment that is not
 * an interruption — after the viewer has hung up.
 *
 * THE TRIGGER IS AN INTENTIONAL HANG-UP, not a mount and not a screen focus. LiveScreen
 * already distinguishes one: a merely suspended socket keeps `isSessionActive` true, so
 * the transition it watches is the real thing.
 *
 * MARKED SEEN AT PRESENTATION, NOT AT MOUNT — MartScreen's martIntroSeen pattern. The
 * in-memory flag is set before the async write so a failed write still cannot double-
 * present within one app session, and a force-quit mid-prompt does not replay it later.
 *
 * The device gate is a convenience. The guarantee is UNIQUE(user_id) on the server, which
 * is the only gate a reinstall cannot clear.
 */

import { useCallback, useEffect, useState } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";

import { useAuth } from "../contexts/AuthContext";
import { getPmfEligibility } from "../services/api/pmf.service";
import { pmfSurveySeenKey, shouldPresentPmfSurvey } from "../components/pmf/pmfEligibility";

export function usePmfSurvey(sessionActive: boolean) {
  const { user } = useAuth();
  const userId = user?.id ?? null;

  const [serverEligible, setServerEligible] = useState<boolean | null>(null);
  const [seenLocally, setSeenLocally] = useState<boolean | null>(null);
  const [visible, setVisible] = useState(false);
  // Set when a hang-up happens, cleared once we have acted on it. Without it the survey
  // would appear on the next re-render after any hang-up in the app's lifetime.
  //
  // STATE, NOT A REF, AND THAT IS THE WHOLE MECHANISM. A ref does not trigger a render,
  // and this hook is declared ABOVE the LiveScreen effect that notifies it — so hook
  // effects run first in the same commit. With a ref the order was: presentation effect
  // reads pending=false and returns, LiveScreen then sets the ref, nothing re-renders,
  // and the effect never runs again because none of its other deps changed. The survey
  // could never appear. As state, the notify schedules the render that re-runs the
  // effect with pending=true.
  const [pending, setPending] = useState(false);

  // Device memory. A read failure falls to "not seen" — the server is what actually
  // prevents a second ask, and withholding on a transient storage error would lose the
  // response for good.
  useEffect(() => {
    let cancelled = false;
    if (!userId) {
      setSeenLocally(null);
      return;
    }
    setSeenLocally(null);
    AsyncStorage.getItem(pmfSurveySeenKey(userId))
      .then((seen) => {
        if (!cancelled) setSeenLocally(seen === "true");
      })
      .catch(() => {
        if (!cancelled) setSeenLocally(false);
      });
    return () => {
      cancelled = true;
    };
  }, [userId]);

  // The server's verdict: session 5 or day 14, whichever comes first, and never twice.
  // Fetched once per signed-in user — the answer only changes across sessions, and this
  // must not add a call to any hot path.
  useEffect(() => {
    let cancelled = false;
    if (!userId) {
      setServerEligible(null);
      return;
    }
    getPmfEligibility()
      .then((res) => {
        if (!cancelled) setServerEligible(res.eligible);
      })
      .catch(() => {
        // Not eligible is the safe direction: the ask is once per account, so a false
        // positive spends the only chance we get.
        if (!cancelled) setServerEligible(false);
      });
    return () => {
      cancelled = true;
    };
  }, [userId]);

  /** Call from LiveScreen's intentional-hang-up transition. */
  const notifySessionEnded = useCallback(() => {
    setPending(true);
  }, []);

  useEffect(() => {
    if (!pending) return;
    if (
      !shouldPresentPmfSurvey({
        serverEligible,
        seenLocally,
        sessionActive,
        hasUser: Boolean(userId),
      })
    ) {
      return;
    }
    setPending(false);
    // In memory first, so a failed write cannot double-present in this app session.
    setSeenLocally(true);
    setVisible(true);
    if (userId) {
      AsyncStorage.setItem(pmfSurveySeenKey(userId), "true").catch(() => {
        // The in-memory guard still holds for this session; the server holds forever.
      });
    }
  }, [pending, serverEligible, seenLocally, sessionActive, userId]);

  const onDone = useCallback(() => {
    setVisible(false);
    setServerEligible(false);
  }, []);

  return { visible, onDone, notifySessionEnded };
}
