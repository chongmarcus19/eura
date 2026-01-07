import { NativeModules, NativeEventEmitter } from 'react-native';

interface MiraVoiceModuleInterface {
  startListening: (wakeWord: string) => Promise<{ success: boolean }>;
  stopListening: () => Promise<{ success: boolean }>;
  isAvailable: () => Promise<{ available: boolean }>;
}

/**
 * Native Voice Recognition Module for iOS
 * 
 * This module bridges to native iOS Speech Recognition framework
 * for "Hey Mira" wake word detection.
 * 
 * Setup Instructions:
 * 1. Add MiraVoiceModule.swift and MiraVoiceModule.m to your Xcode project
 * 2. Add Speech framework to your project
 * 3. Ensure permissions are set in app.json:
 *    - NSMicrophoneUsageDescription
 *    - NSSpeechRecognitionUsageDescription
 * 4. Build the iOS app with Xcode or EAS Build
 * 
 * Usage:
 * ```typescript
 * import { MiraVoiceModule } from './utils/nativeVoiceModule';
 * 
 * // Start listening for wake word
 * await MiraVoiceModule.startListening('Hey Mira');
 * 
 * // Listen for wake word detection events
 * MiraVoiceModule.addListener('onWakeWordDetected', (event) => {
 *   console.log('Wake word detected!', event.transcript);
 * });
 * 
 * // Stop listening
 * await MiraVoiceModule.stopListening();
 * ```
 */

// Check if native module is available
const MiraVoiceNative = NativeModules.MiraVoiceModule as MiraVoiceModuleInterface | undefined;

// Create event emitter if module is available
const eventEmitter = MiraVoiceNative ? new NativeEventEmitter(NativeModules.MiraVoiceModule) : null;

export const MiraVoiceModule = {
  /**
   * Check if native speech recognition is available
   */
  isAvailable: async (): Promise<boolean> => {
    if (!MiraVoiceNative) {
      console.warn('MiraVoiceModule: Native module not found. Wake word detection not available.');
      return false;
    }
    
    try {
      const result = await MiraVoiceNative.isAvailable();
      return result.available;
    } catch (error) {
      console.error('MiraVoiceModule: Error checking availability', error);
      return false;
    }
  },

  /**
   * Start listening for wake word
   * @param wakeWord - The wake word to detect (e.g., "Hey Mira")
   */
  startListening: async (wakeWord: string = 'Hey Mira'): Promise<boolean> => {
    if (!MiraVoiceNative) {
      console.warn('MiraVoiceModule: Native module not found. Using fallback mode.');
      return false;
    }

    try {
      const result = await MiraVoiceNative.startListening(wakeWord);
      return result.success;
    } catch (error) {
      console.error('MiraVoiceModule: Error starting listening', error);
      return false;
    }
  },

  /**
   * Stop listening for wake word
   */
  stopListening: async (): Promise<boolean> => {
    if (!MiraVoiceNative) {
      return false;
    }

    try {
      const result = await MiraVoiceNative.stopListening();
      return result.success;
    } catch (error) {
      console.error('MiraVoiceModule: Error stopping listening', error);
      return false;
    }
  },

  /**
   * Add listener for wake word detection events
   * @param callback - Called when wake word is detected
   * @returns Subscription that can be removed
   */
  addListener: (callback: (event: { transcript: string }) => void) => {
    if (!eventEmitter) {
      console.warn('MiraVoiceModule: Event emitter not available');
      return { remove: () => {} };
    }

    const subscription = eventEmitter.addListener('onWakeWordDetected', callback);
    return subscription;
  },
};
