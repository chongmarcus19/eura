import { requireOptionalNativeModule } from 'expo-modules-core';

// requireOptionalNativeModule returns null if the native binary isn't compiled yet.
// This prevents a hard crash and lets us log a useful debug message instead.
const NativeAudio = requireOptionalNativeModule('Audio');

if (__DEV__) {
  if (NativeAudio) {
    console.log('[Audio] Native module loaded successfully');
  } else {
    console.warn(
      '[Audio] Native module not found. Did pod install succeed? ' +
      'Check that the Audio pod appears in ios/Podfile and run: npx expo run:ios --device'
    );
  }
}

export default NativeAudio;
export * from './AudioModule.types';
