/**
 * useBridgeTTS — Plays Eura's voice (OpenAI nova) during the bridge flow.
 * Fetches TTS audio from backend, plays via expo-av Audio.Sound.
 * Gracefully degrades: if TTS fails, bridge continues silently.
 */

import { useRef, useCallback, useEffect, useState } from "react";
import { Audio } from "expo-av";
import { synthesizeBridgeTTS } from "../services/api/bridge.service";

export function useBridgeTTS() {
  const soundRef = useRef<Audio.Sound | null>(null);
  const [isSpeaking, setIsSpeaking] = useState(false);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (soundRef.current) {
        soundRef.current.unloadAsync().catch(() => {});
        soundRef.current = null;
      }
    };
  }, []);

  /**
   * Speak text using Eura's voice. Fire-and-forget — does not block.
   * If already speaking, stops current audio first.
   */
  const speak = useCallback(async (text: string) => {
    if (!text || text.length < 3) return;

    try {
      // Stop any current playback
      if (soundRef.current) {
        await soundRef.current.stopAsync().catch(() => {});
        await soundRef.current.unloadAsync().catch(() => {});
        soundRef.current = null;
      }

      setIsSpeaking(true);

      // Configure audio session for playback
      await Audio.setAudioModeAsync({
        playsInSilentModeIOS: true,
        staysActiveInBackground: false,
        shouldDuckAndroid: true,
      });

      // Fetch TTS audio from backend
      const audioDataUri = await synthesizeBridgeTTS(text);

      // Create sound without status callback first, then attach it
      // This avoids a race where the callback fires before soundRef is set
      const { sound } = await Audio.Sound.createAsync(
        { uri: audioDataUri },
        { shouldPlay: true, volume: 1.0 },
      );

      soundRef.current = sound;

      // Now attach the playback status callback (soundRef is set)
      sound.setOnPlaybackStatusUpdate((status) => {
        if (status.isLoaded && status.didJustFinish) {
          setIsSpeaking(false);
          sound.unloadAsync().catch(() => {});
          if (soundRef.current === sound) {
            soundRef.current = null;
          }
        }
      });
    } catch (error) {
      // Graceful degradation — bridge works without voice
      console.warn("[BridgeTTS] Failed to play TTS:", error);
      setIsSpeaking(false);
    }
  }, []);

  const stop = useCallback(async () => {
    if (soundRef.current) {
      await soundRef.current.stopAsync().catch(() => {});
      await soundRef.current.unloadAsync().catch(() => {});
      soundRef.current = null;
    }
    setIsSpeaking(false);
  }, []);

  return { speak, stop, isSpeaking };
}
