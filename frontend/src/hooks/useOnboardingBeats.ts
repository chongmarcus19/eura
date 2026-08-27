/**
 * useOnboardingBeats — the Beat 2-5 state machine.
 *
 * Replaces usePostOnboardingBridge. Same shape as the flow it supersedes: a nav
 * param mounts it, an enum drives an overlay rendered inside LiveScreen, clips
 * are sequenced on resolved promises, and it dismisses itself by transitioning
 * to "done". What changed is the content, not the pattern.
 *
 * WHY IT LIVES INSIDE LiveScreen: Beat 5 pre-connects Hume so the handshake is
 * done before the user speaks in Beat 6. useHumeEVI closes its socket on
 * unmount, so a hook mounted in the onboarding stack would throw that handshake
 * away on navigation. Mounting once, here, is the only arrangement where the
 * pre-connection survives.
 *
 * WHY expo-audio AND NOT modules/audio: the native module is a raw-PCM sink
 * (int16/48k/mono, no decoder, no file input) and emits no playback-finished
 * event — the very signal every transition below depends on. useBridgeTTS is
 * the incumbent MP3 player and already has didJustFinish.
 */

import { useState, useCallback, useEffect, useRef } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { useBridgeTTS } from "./useBridgeTTS";
import { EURA_AUDIO, ONBOARDING_TIMELINES, type EuraAudioTimeline } from "../assets/euraAudio";
import { persistWithRetry } from "../utils/persistWithRetry";
import * as onboardingService from "../services/api/onboarding.service";
import * as authService from "../services/api/auth.service";
import { ONBOARDING_KEYS } from "../services/api/config";
import { prefetchFeed } from "../services/api/mart.service";

/**
 * 3.5 is not a typo. The location beat was inserted AFTER the numbering was
 * signed off and quoted all over the place — COPY.md, the coaching prompt's
 * "Beat 6 opener", half a dozen board entries. Renumbering 4-6 would have made
 * every one of those references silently wrong; a fractional beat leaves them
 * all true and says plainly where this one was added.
 */
export type Beat = 2 | 3 | 3.5 | 4 | 5 | 6;

/**
 * Set once the beats have actually played, separately from hasCompletedOnboarding.
 * Cleared by AuthContext whenever the account on this device changes — it is
 * device-scoped, not user-scoped, so nothing else stops it leaking between users.
 */
export const BEATS_COMPLETED_KEY = ONBOARDING_KEYS.BEATS_COMPLETED;

/**
 * Dwell used when a beat has no clip. All 11 clips are rendered and registered,
 * so nothing hits this today — it exists so that a key added to the resolver
 * without a matching MP3 costs a pause rather than a crash or a skipped beat.
 */
const SILENT_DWELL_MS = 1200;

interface Params {
  /** True only for a first run — LiveScreen derives this from the nav param + storage. */
  active: boolean;
  /** From useHumeEVI. Called before connect (Beat 5) so the mic never comes up hot. */
  setMicPaused: (paused: boolean) => void;
  /** From useHumeEVI. */
  connectVoice: () => Promise<void>;
}

export function useOnboardingBeats({ active, setMicPaused, connectVoice }: Params) {
  const [beat, setBeat] = useState<Beat>(2);
  // `completed` is the beats finishing; `isDone` folds in "never started". These
  // must stay separate — `active` arrives false and flips true only after the
  // storage check resolves, so seeding isDone from it would latch done forever.
  const [completed, setCompleted] = useState(false);
  const isDone = !active || completed;
  const [gender, setGender] = useState<string | null>(null);
  const [chips, setChips] = useState<string[]>([]);
  const [laneConfirmed, setLaneConfirmed] = useState(false);
  const [arrivalReady, setArrivalReady] = useState(false);
  const [subtitle, setSubtitle] = useState<string | null>(null);

  const { playBundled, isSpeaking, stop, audioLevel } = useBridgeTTS();

  // One-shot guards. Effects below are keyed on `beat`, and a re-render mid-clip
  // must not restart it.
  const enteredRef = useRef<Set<Beat>>(new Set());
  const arrivalSoundStartedRef = useRef(false);
  const cancelledRef = useRef(false);
  // Beat 3 advances only when its reaction clip ENDS (~2s), so Continue stays
  // live and re-tappable that whole time. Without this, a double-tap fires the
  // persist writes twice and restarts the clip under itself.
  const laneConfirmedRef = useRef(false);
  const lanePersistenceRef = useRef<Promise<void> | null>(null);

  /**
   * Play a clip if we have it, otherwise dwell. Resolves when the beat may advance.
   *
   * Dwells on FAILED playback too, not just a missing clip. A build without the
   * expo-audio pod returns immediately from every play, and without this the six
   * beats blow past in one frame — the user sees the flow flicker and land on Live
   * rather than a silent-but-correctly-paced onboarding.
   */
  const playOrDwell = useCallback(
    async (asset: number | null, timeline?: EuraAudioTimeline) => {
      try {
        const played =
          asset == null
            ? false
            : await playBundled(asset, {
                timeline,
                onCaptionChange: setSubtitle,
              });
        if (!played) {
          await new Promise((r) => setTimeout(r, SILENT_DWELL_MS));
        }
      } finally {
        setSubtitle(null);
      }
    },
    [playBundled],
  );

  const finish = useCallback(async () => {
    // The server marks onboarding ready only after the style and gender writes
    // settle. Await that chain before asking Mart for the first drop.
    if (lanePersistenceRef.current) await lanePersistenceRef.current;
    void prefetchFeed();
    // Keep capture suppressed across the overlay handoff. LiveScreen owns the
    // recorded Beat 6 opener and releases the mic only after that clip ends, so
    // Hume never mistakes Eura's bundled question for the user's first answer.
    try {
      // GREETING_SEEN rides along because sitting through the beats IS meeting her.
      // Without it, LiveScreen's first-run welcome card ("Hi, I'm Eura / Tap the orb
      // to start") pops the instant this overlay unmounts — over a live session, on
      // top of the question she just asked.
      await AsyncStorage.multiSet([
        [BEATS_COMPLETED_KEY, "true"],
        [ONBOARDING_KEYS.FIRST_SESSION_PENDING, "true"],
        [ONBOARDING_KEYS.GREETING_SEEN, "true"],
      ]);
      await AsyncStorage.removeItem(ONBOARDING_KEYS.BEATS_PENDING);
    } catch (err) {
      // A lost flag means the beats replay once on next launch — annoying, not broken.
      console.warn("[onboarding] could not persist beats-completed flag", err);
    } finally {
      // Do not reveal the live stage until its pending marker has settled. An
      // immediate hang-up could otherwise remove the marker just before this
      // function raced in and recreated it.
      setBeat(6);
      setCompleted(true);
    }
  }, []);

  // EuraArrival calls this at the exact moment its visual clock starts. Starting
  // on component mount ran the sound up to ~200ms ahead while the component was
  // still resolving the system Reduce Motion preference.
  const startArrival = useCallback(
    (onAudioStart: () => void) => {
      if (arrivalSoundStartedRef.current) {
        onAudioStart();
        return;
      }
      arrivalSoundStartedRef.current = true;
      const asset = EURA_AUDIO.onboarding.precisionLock();
      if (asset == null) {
        onAudioStart();
        return;
      }
      void playBundled(asset, { onPlaybackStart: onAudioStart }).then((played) => {
        if (!played) onAudioStart();
      });
    },
    [playBundled],
  );

  // --- Beat 2: intro. Plays after the arrival and advances to the chips on its own. ---
  useEffect(() => {
    if (!active || isDone || beat !== 2 || !arrivalReady || enteredRef.current.has(2)) return;
    enteredRef.current.add(2);
    (async () => {
      await playOrDwell(EURA_AUDIO.onboarding.intro(), ONBOARDING_TIMELINES.intro);
      if (!cancelledRef.current) setBeat(3);
    })();
  }, [active, isDone, beat, arrivalReady, playOrDwell]);

  // --- Beat 3.5: the location ask. ---
  //
  // The clip plays once on entry; the step itself waits for a pick or a skip.
  // Unlike the other beats this one does not self-advance when the audio ends —
  // there is a search field on screen, and advancing out from under someone who
  // is typing is worse than a beat with no timer.
  //
  // NOT A PERMISSION PROMPT. See LocationStep's header: this is the settings
  // city picker, moved forward. The standing "no location ask" constraint
  // (#775.2) was about expo-location's GPS prompt, which audit F2 deleted.
  useEffect(() => {
    if (!active || isDone || beat !== 3.5 || enteredRef.current.has(3.5)) return;
    enteredRef.current.add(3.5);
    (async () => {
      await playOrDwell(EURA_AUDIO.onboarding.locationAsk(), ONBOARDING_TIMELINES.locationAsk);
    })();
  }, [active, isDone, beat, playOrDwell]);

  // --- Beat 4: the Pinterest line. ---
  //
  // STILL NO GPS PROMPT HERE, and none in Beat 3.5 either. An earlier pass
  // relocated the bridge's location REQUEST into this beat, since deleting the
  // bridge had removed the app's only location ask. That was cut on review
  // (board #775): location permission ships when weather coaching ships, not
  // before. Audit F2 then removed expo-location outright. Beat 3.5 asks for a
  // city the user picks from a list — no device access, no permission dialog —
  // so that decision is untouched. useHumeEVI still builds its WS URL without
  // &lat=&lon=, which readCachedLocation() already handles by returning null.
  useEffect(() => {
    if (!active || isDone || beat !== 4 || enteredRef.current.has(4)) return;
    enteredRef.current.add(4);
    (async () => {
      await playOrDwell(EURA_AUDIO.onboarding.pinterestAsk(), ONBOARDING_TIMELINES.pinterestAsk);
    })();
  }, [active, isDone, beat, playOrDwell]);

  // --- Beat 5: connect Hume for the first live opener. ---
  //
  // No personalized readback anymore (board first-session-coaching #6: none of
  // the seven lines landed, and the call was to cut the beat rather than find
  // replacement copy). This still exists as a state — the orb still needs a
  // moment on screen while Hume connects and she asks Q1.
  //
  // The connect happens HERE and not on entering Beat 4, which is where the
  // design spec suggested it (it allows "Beat 4 or 5"). Beat 4 is Pinterest, and
  // Pinterest OAuth opens the system browser — the app backgrounds, and
  // useHumeEVI's AppState handler disconnects a live session on background. So
  // connecting at Beat 4 would tear itself down for every user who actually
  // connects, which is precisely the group we most want to keep.
  //
  // The final opener used to be another bundled clip. Unlike the short beats,
  // it repeatedly stalled AVPlayer on physical iPhones. LiveScreen now injects
  // a private opener marker after this overlay releases the speaker, so Hume's
  // native live-audio path voices the exact line instead.
  useEffect(() => {
    if (!active || isDone || beat !== 5 || enteredRef.current.has(5)) return;
    enteredRef.current.add(5);

    // ORDER IS LOAD-BEARING. ws.onopen calls startRecording(), which opens a
    // fresh UNMUTED mic, and only then re-derives from the refs applyMicState()
    // reads. Pausing first means the mic is muted the instant it exists.
    // Reversed, there is a live window where it hears Eura's own clips.
    setMicPaused(true);
    (async () => {
      // Fully release expo-audio before Hume opens the native PCM input/output
      // session. Keeping the short entrance cue alive during this handoff caused
      // AVPlayer to stall on physical iPhones and could leave Hume with a silent
      // output route even though its socket connected successfully.
      await stop();
      try {
        await connectVoice();
      } catch (err) {
        // The first-session stage exposes the disconnected/retry state; audio
        // onboarding itself is complete and must not be replayed.
        console.warn("[onboarding] Hume connect failed; first session can retry on demand", err);
      }
      if (cancelledRef.current) return;
      await finish();
    })();
  }, [active, isDone, beat, setMicPaused, stop, connectVoice, finish]);

  useEffect(() => {
    return () => {
      cancelledRef.current = true;
      stop();
    };
  }, [stop]);

  // --- Beat 3 actions ---

  const toggleChip = useCallback((id: string) => {
    setChips((prev) => {
      if (prev.includes(id)) return prev.filter((c) => c !== id);
      if (prev.length >= 3) return prev; // Max 3, per spec.
      return [...prev, id];
    });
  }, []);

  const selectGender = useCallback((id: string) => {
    setGender(id);
  }, []);

  /**
   * Confirm the Beat 3 picks. Fires the reaction clip IMMEDIATELY and persists behind it
   * — the clip is what makes this feel like a conversation rather than a form,
   * and it must never wait on the network.
   */
  const confirmLane = useCallback(() => {
    if (laneConfirmedRef.current) return;
    laneConfirmedRef.current = true;
    // Replace the completed form immediately. The spoken reaction may take a
    // beat to start (or be inaudible on a muted phone); the visual transition is
    // the acknowledgement, so that time never reads as network latency.
    setLaneConfirmed(true);

    const pickedGender = gender;
    const pickedChips = [...chips];

    void (async () => {
      await playOrDwell(EURA_AUDIO.onboarding.reaction(), ONBOARDING_TIMELINES.reaction);
      if (!cancelledRef.current) setBeat(3.5);
    })();

    // Persist style FIRST, including an intentional empty selection, then mark
    // onboarding complete with gender. The backend uses completion as the Mart
    // build gate, so this ordering is the correctness boundary.
    lanePersistenceRef.current = (async () => {
      const startedAt = Date.now();
      await persistWithRetry("aesthetic chips", () =>
        // No users.aesthetic_chips column exists. preferredStyles normalizes to
        // style_dna.style_preferences.aesthetic_references, which mart and
        // coaching already read. The colour arrays are required by the request
        // model and sent empty deliberately — the backend deep-merges, so this
        // cannot clobber Pinterest or coaching taste.
        authService.updateStyleProfile({
          preferredStyles: pickedChips,
          favoriteColors: [],
          avoidColors: [],
        }),
      );
      if (pickedGender) {
        await persistWithRetry("gender", () => onboardingService.completeOnboarding(pickedGender));
      }
      console.info(`[onboarding] taste_write_settle_ms=${Date.now() - startedAt}`);
    })();
  }, [chips, gender, playOrDwell]);

  // --- Beat 3.5 actions (both land on Beat 4; skipping costs only weather) ---
  //
  // LocationStep has already written the city by the time either fires — it
  // saves through useCityPicker and advances on success, so there is nothing to
  // persist here and nothing for `finish()` to await.
  const leaveLocation = useCallback(() => setBeat(4), []);

  // --- Beat 4 actions (both land on Beat 5; skipping costs no data) ---
  const leavePinterest = useCallback(() => setBeat(5), []);
  const markArrivalComplete = useCallback(() => setArrivalReady(true), []);

  return {
    beat,
    isDone,
    isSpeaking,
    audioLevel,
    arrivalReady,
    subtitle,
    gender,
    chips,
    laneConfirmed,
    selectGender,
    toggleChip,
    confirmLane,
    leaveLocation,
    leavePinterest,
    startArrival,
    markArrivalComplete,
  };
}
