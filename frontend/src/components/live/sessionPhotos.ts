import type { InvocationPhoto } from "./invocationPhoto";

export const MAX_SESSION_PHOTOS = 12;

/** Add a new photo, or move a re-shared photo to the current (last) position. */
export function shareSessionPhoto(
  photos: InvocationPhoto[],
  photo: InvocationPhoto,
  sharedAt = Date.now(),
): InvocationPhoto[] {
  const next = [...photos.filter((entry) => entry.id !== photo.id), { ...photo, sharedAt }];
  return next.slice(-MAX_SESSION_PHOTOS);
}
