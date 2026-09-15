/**
 * First-drop build polling decision for the Mart screen.
 *
 * The backend answers `building: true` until the drop is persisted and
 * `build_failed: true` once it has given up, so the server is the authority on
 * when to stop. The client used to stop after a fixed 30 polls (~2 min): a build
 * that ran long — or one the server restarted — outlived the loader, and because
 * the counter was never reset, Retry went straight back to the error. This keeps
 * only a wall-clock safety net, anchored to when the wait began.
 */

export const BUILD_POLL_MS = 4000;
// Past the server's own bounded retries, so the server's `build_failed` normally
// ends the wait first. Prod first builds (15 users, 2026-09-04..15): median 106s,
// 7 over two minutes, the slowest 369s — a single slow build plus a restart.
export const MAX_BUILD_WAIT_MS = 10 * 60 * 1000;

export type BuildPollAction = "done" | "failed" | "poll" | "timeout";

export function nextBuildPollAction(args: {
  building: boolean;
  buildFailed: boolean;
  waitStartedAt: number | null;
  now: number;
}): BuildPollAction {
  if (args.buildFailed) return "failed";
  if (!args.building) return "done";
  const startedAt = args.waitStartedAt ?? args.now;
  return args.now - startedAt >= MAX_BUILD_WAIT_MS ? "timeout" : "poll";
}

/** A request error while a build is being awaited keeps polling rather than ending the wait. */
export function shouldPollAfterError(waitStartedAt: number | null, now: number): boolean {
  return waitStartedAt !== null && now - waitStartedAt < MAX_BUILD_WAIT_MS;
}
