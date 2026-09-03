export interface FirstPlaybackRearmState {
  alreadyRearmed: boolean;
  audioChunks: number;
  socketOpen: boolean;
  micLive: boolean;
}

/** Give iOS time to finish category/override/configuration changes before rebuilding input. */
export const MIC_ROUTE_SETTLE_MS = 300;

export function micRouteSettleDelayMs(
  recoveryRequestedAt: number,
  lastRouteChangeAt: number,
  now: number,
): number {
  const quietPeriodStartsAt = Math.max(recoveryRequestedAt, lastRouteChangeAt);
  return Math.max(0, quietPeriodStartsAt + MIC_ROUTE_SETTLE_MS - now);
}

/**
 * iOS can leave the input graph alive-but-silent after the first output route settles. PCM
 * callbacks may continue in that state, so the ordinary heartbeat cannot detect it. Rebuilding
 * capture once, after the first audible response on each socket, gives the user a known-good mic
 * before the UI claims Eura is listening again.
 */
export function shouldRearmAfterFirstPlayback(state: FirstPlaybackRearmState): boolean {
  return !state.alreadyRearmed && state.audioChunks > 0 && state.socketOpen && state.micLive;
}
