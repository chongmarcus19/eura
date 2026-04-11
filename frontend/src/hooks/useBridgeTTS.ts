/**
 * useBridgeTTS — Plays Eura's voice (OpenAI nova) during the bridge flow.
 * Fetches TTS audio from backend, plays via expo-audio AudioPlayer.
 * Gracefully degrades: if TTS fails, bridge continues silently.
 *
 * expo-audio is loaded lazily to avoid crashing when the native runtime
 * isn't ready yet (SDK 55 bridgeless architecture).
 */

import { useRef, useCallback, useState } from "react";
import { synthesizeBridgeTTS } from "../services/api/bridge.service";

export function useBridgeTTS() {
  const [isSpeaking, setIsSpeaking] = useState(false);
  const playerRef = useRef<any>(null);
  const subscriptionRef = useRef<any>(null);

  const getPlayer = useCallback(async () => {
    if (playerRef.current) return playerRef.current;

    const { AudioPlayer, AudioModule } = require("expo-audio");

    // Configure audio session for playback
    AudioModule.setAudioMode({
      playsInSilentMode: true,
      shouldRouteThroughEarpiece: false,
    });

    const player = new AudioPlayer(null);
    playerRef.current = player;

    subscriptionRef.current = player.addListener(
      "playbackStatusUpdate",
      (status: any) => {
        if (status.playing === false) {
          setIsSpeaking(false);
        }
      }
    );

    return player;
  }, []);

  const speak = useCallback(
    async (text: string) => {
      if (!text || text.length < 3) return;

      try {
        const player = await getPlayer();
        player.pause();
        setIsSpeaking(true);

        const audioDataUri = await synthesizeBridgeTTS(text);
        player.replace({ uri: audioDataUri });
        player.play();
      } catch (error) {
        // Graceful degradation — bridge works without voice
        console.warn("[BridgeTTS] Failed to play TTS:", error);
        setIsSpeaking(false);
      }
    },
    [getPlayer]
  );

  const stop = useCallback(async () => {
    if (playerRef.current) {
      playerRef.current.pause();
    }
    setIsSpeaking(false);
  }, []);

  return { speak, stop, isSpeaking };
}
