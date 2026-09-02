import { manipulateAsync, SaveFormat } from "expo-image-manipulator";

export type InvocationPhotoSource = "camera" | "library";

export interface InvocationPhoto {
  id: string;
  uri: string;
  base64: string;
  source: InvocationPhotoSource;
  sharedAt: number;
}

const INVOCATION_PHOTO_MAX_WIDTH = 1280;
const INVOCATION_PHOTO_QUALITY = 0.7;

function photoId(): string {
  return `photo-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

/** Normalize every user-supplied photo before it crosses either conversation door. */
export async function prepareInvocationPhoto(
  uri: string,
  source: InvocationPhotoSource,
): Promise<InvocationPhoto> {
  const sized = await manipulateAsync(uri, [{ resize: { width: INVOCATION_PHOTO_MAX_WIDTH } }], {
    compress: INVOCATION_PHOTO_QUALITY,
    format: SaveFormat.JPEG,
    base64: true,
  });
  if (!sized.base64) throw new Error("Photo preparation returned no image data");
  return {
    id: photoId(),
    uri: sized.uri,
    base64: sized.base64,
    source,
    sharedAt: Date.now(),
  };
}
