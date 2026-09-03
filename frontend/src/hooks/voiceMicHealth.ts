export interface FirstPlaybackRearmState {
  alreadyRearmed: boolean;
  audioChunks: number;
  socketOpen: boolean;
  micLive: boolean;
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
