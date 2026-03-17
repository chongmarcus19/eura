import { requireOptionalNativeModule } from 'expo-modules-core';

// requireOptionalNativeModule returns null if the native binary isn't compiled yet
// (e.g. running in Expo Go or before npx expo run:ios). This prevents a hard crash
// at startup and lets isReady() return false gracefully.
const ExpoNativePhoto = requireOptionalNativeModule('ExpoNativePhoto');

/**
 * Capture a full-resolution JPEG from the active camera session (LiveKit's AVCaptureSession).
 * Returns a base64-encoded JPEG string. Zero screen disruption — no session teardown.
 *
 * Rejects with:
 *   "NO_SESSION"     — no active capture session (LiveKit not connected yet)
 *   "BUSY"           — a capture is already in progress (concurrent snap)
 *   "TIMEOUT"        — AVFoundation delegate did not fire within 5 seconds
 *   "CAPTURE_FAILED" — AVFoundation reported an error
 *   "NOT_AVAILABLE"  — native module not compiled (needs npx expo run:ios)
 */
export async function capturePhoto(): Promise<string> {
  if (!ExpoNativePhoto) {
    throw new Error('ExpoNativePhoto native module not available — run npx expo run:ios to compile it');
  }
  return ExpoNativePhoto.capturePhoto();
}

/**
 * True when LiveKit's AVCaptureSession has been detected and
 * AVCapturePhotoOutput has been successfully attached to it.
 * Returns false if the native module is not compiled.
 */
export function isReady(): boolean {
  if (!ExpoNativePhoto) return false;
  return ExpoNativePhoto.isReady();
}
