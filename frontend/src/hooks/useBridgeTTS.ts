/**
 * useBridgeTTS — Plays Eura's voice (OpenAI nova) during the bridge flow.
 * Fetches TTS audio from backend, plays via expo-audio AudioPlayer.
 * Gracefully degrades: if TTS fails, bridge continues silently.
 */

import { useRef, useCallback, useEffect, useState } from "react";
import { useAudioPlayer, AudioModule } from "expo-audio";
import { synthesizeBridgeTTS } from "../services/api/bridge.service";

export function useBridgeTTS() {
  const player = useAudioPlayer(null);
  const [isSpeaking, setIsSpeaking] = useState(false);

  // Listen for playback completion
  useEffect(() => {
    const subscription = player.addListener("playbackStatusUpdate", (status) => {
      if (status.playing === false && isSpeaking) {
        setIsSpeaking(false);
      }
    });
    return () => subscription.remove();
  }, [player, isSpeaking]);

  const speak = useCallback(async (text: string) => {
    if (!text || text.length < 3) return;

    try {
      // Stop any current playback
      player.pause();

      setIsSpeaking(true);

      // Configure audio session for playback
      AudioModule.setAudioMode({
        playsInSilentMode: true,
        shouldRouteThroughEarpiece: false,
      });

      // Fetch TTS audio from backend
      const audioDataUri = await synthesizeBridgeTTS(text);

      // Replace source and play
      player.replace({ uri: audioDataUri });
      player.play();
    } catch (error) {
      // Graceful degradation — bridge works without voice
      console.warn("[BridgeTTS] Failed to play TTS:", error);
      setIsSpeaking(false);
    }
  }, [player]);

  const stop = useCallback(async () => {
    player.pause();
    setIsSpeaking(false);
  }, [player]);

  return { speak, stop, isSpeaking };
}
