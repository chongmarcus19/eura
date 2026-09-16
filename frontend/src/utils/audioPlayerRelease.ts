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
 */

export const RELEASE_DRAIN_MS = 350;

type NativePlayer = { pause?: () => void; remove?: () => void };
type Scheduler = (callback: () => void, ms: number) => unknown;

export function releaseNativePlayer(
  player: NativePlayer,
  finishedNaturally: boolean,
  schedule: Scheduler = setTimeout,
): void {
  const remove = () => {
    try {
      player.remove?.();
    } catch {
      // The native object may already have been released during an interruption.
    }
  };
  if (finishedNaturally) {
    // Already stopped at the end of its item — no pause, just a delayed free.
    schedule(remove, RELEASE_DRAIN_MS);
    return;
  }
  try {
    player.pause?.();
  } catch {
    // Same as above.
  }
  remove();
}
