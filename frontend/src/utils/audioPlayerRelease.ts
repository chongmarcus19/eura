/**
 * Native audio player teardown for bundled clips.
 *
 * expo-audio reports `didJustFinish` when AVPlayer's item reaches its end, but
 * the last samples can still be in the output buffer (tens of ms on the
 * speaker, 150-250ms on Bluetooth). Pausing and removing the player on that
 * event throws them away — audible only on clips whose final consonant sits
 * close to the end of the file (location_ask.mp3: "based" lost its "-sed").
 *
 * So a clip that finished naturally is left alone to drain and removed after a
 * grace window; a clip that is being interrupted (stop, superseded) is still
 * paused and removed immediately.
 *
 * THE DRAIN MUST NOT OUTLIVE ITS SILENCE. A pending release freed its player
 * mid-way through the NEXT clip when one followed straight after — beat 5's
 * handoff line starts the moment the user taps past Pinterest, and the previous
 * player's teardown landed inside it and cut it off (reported 2026-09-16). The
 * tail only matters when nothing follows, so a caller starting a new clip
 * flushes pending drains first: `releaseNativePlayer` returns the flush.
 */

export const RELEASE_DRAIN_MS = 350;

type NativePlayer = { pause?: () => void; remove?: () => void };
type Scheduler = (callback: () => void, ms: number) => unknown;
type Canceller = (handle: unknown) => void;

/** Runs the deferred teardown now; a no-op once it has already run. */
export type FlushRelease = () => void;

export function releaseNativePlayer(
  player: NativePlayer,
  finishedNaturally: boolean,
  schedule: Scheduler = setTimeout,
  cancel: Canceller = clearTimeout as Canceller,
): FlushRelease | null {
  let done = false;
  const remove = () => {
    if (done) return;
    done = true;
    try {
      player.remove?.();
    } catch {
      // The native object may already have been released during an interruption.
    }
  };
  if (finishedNaturally) {
    // Already stopped at the end of its item — no pause, just a delayed free.
    const handle = schedule(remove, RELEASE_DRAIN_MS);
    return () => {
      if (done) return;
      cancel(handle);
      remove();
    };
  }
  try {
    player.pause?.();
  } catch {
    // Same as above.
  }
  remove();
  return null;
}
