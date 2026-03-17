import { requireOptionalNativeModule } from 'expo-modules-core';

// requireOptionalNativeModule returns null if the native binary isn't compiled yet.
const ExpoNativePhoto = requireOptionalNativeModule('ExpoNativePhoto');

// Eagerly touch the module here at import time so that OnCreate fires immediately,
// registering the AVCaptureSessionDidStartRunning observer BEFORE LiveKit starts the
// camera. With New Architecture (JSI), native modules can initialize lazily on first
// JS method call — if that happens after the camera is already running, we miss the
// notification and isReady() always returns false.
try { ExpoNativePhoto?.isReady(); } catch (e) { console.warn('[ExpoNativePhoto] Module init error:', e); }

/**
 * Capture a full-resolution JPEG from the active camera session (LiveKit's AVCaptureSession).
 * Returns a base64-encoded JPEG string. Zero screen disruption — no session teardown.
 *
 * Rejects with:
 *   "NO_SESSION"     — no active capture session (LiveKit not connected yet)
 *   "NO_CONNECTION"  — no active video connection (camera disabled or session reconfigured)
 *   "BUSY"           — a capture is already in progress (concurrent snap)
 *   "TIMEOUT"        — AVFoundation delegate did not fire within 5 seconds
 *   "CAPTURE_FAILED" — AVFoundation reported an error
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

/**
 * True if the native module binary is compiled and loaded.
 * False means npx expo run:ios hasn't been run yet.
 * Distinct from isReady() which also requires the camera session to be running.
 */
export function isModuleLoaded(): boolean {
  return ExpoNativePhoto !== null;
}
