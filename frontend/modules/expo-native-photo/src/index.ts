import { requireNativeModule } from 'expo-modules-core';

const ExpoNativePhoto = requireNativeModule('ExpoNativePhoto');

/**
 * Capture a full-resolution JPEG from the active camera session (LiveKit's AVCaptureSession).
 * Returns a base64-encoded JPEG string. Zero screen disruption — no session teardown.
 *
 * Rejects with:
 *   "NO_SESSION" — no active capture session (LiveKit not connected yet)
 *   "BUSY"       — a capture is already in progress (concurrent snap)
 *   "TIMEOUT"    — AVFoundation delegate did not fire within 5 seconds
 *   "CAPTURE_FAILED" — AVFoundation reported an error
 */
export async function capturePhoto(): Promise<string> {
  return ExpoNativePhoto.capturePhoto();
}

/**
 * True when LiveKit's AVCaptureSession has been detected and
 * AVCapturePhotoOutput has been successfully attached to it.
 */
export function isReady(): boolean {
  return ExpoNativePhoto.isReady();
}
