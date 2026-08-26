import React, { useEffect, useState } from "react";
import { Linking, TouchableOpacity, View } from "react-native";
import Animated, { FadeIn, FadeOut } from "react-native-reanimated";
import type { SharedValue } from "react-native-reanimated";
import { Camera as CameraIcon, Mic, MicOff } from "lucide-react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { MiraOrb } from "../MiraOrb";
import { AppText as Text } from "../ui/AppText";
import { ConstellationBackdrop } from "../ui/ConstellationBackdrop";
import { HangerLoader } from "../ui/HangerLoader";
import type { AgentState, ConnectionStatus } from "../../hooks/useHumeEVI";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";

interface FirstSessionStageProps {
  connectionStatus: ConnectionStatus;
  agentState: AgentState;
  agentTranscript: string;
  audioLevel: SharedValue<number>;
  isSessionActive: boolean;
  isAudioEnabled: boolean;
  isSidecarConnected: boolean;
  isMicPermissionDenied: boolean;
  error: string | null;
  isShowingEura: boolean;
  openerState: "pending" | "playing" | "done";
  openerText: string;
  onOrbPress: () => void;
  onToggleAudio: () => void;
  onOpenCamera: () => void;
}

const SUBTITLE_HOLD_MS = 350;

/**
 * The first live conversation, visually separated from Home.
 *
 * Voice and sidecar still live in LiveScreen; this is presentation only. That
 * keeps the preconnected Hume session intact while making first contact feel
 * like one continuous experience instead of dropping into the product chrome.
 */
export function FirstSessionStage({
  connectionStatus,
  agentState,
  agentTranscript,
  audioLevel,
  isSessionActive,
  isAudioEnabled,
  isSidecarConnected,
  isMicPermissionDenied,
  error,
  isShowingEura,
  openerState,
  openerText,
  onOrbPress,
  onToggleAudio,
  onOpenCamera,
}: FirstSessionStageProps) {
  const { colors } = useTheme();
  const [subtitle, setSubtitle] = useState<string | null>(null);

  useEffect(() => {
    if (agentState === "speaking" && agentTranscript) {
      setSubtitle(agentTranscript);
      return;
    }
    if (!subtitle) return;
    const timer = setTimeout(() => setSubtitle(null), SUBTITLE_HOLD_MS);
    return () => clearTimeout(timer);
  }, [agentState, agentTranscript, subtitle]);

  const orbState =
    connectionStatus === "connecting"
      ? "thinking"
      : connectionStatus === "error" || connectionStatus === "disconnected"
        ? "idle"
        : openerState === "pending"
          ? "thinking"
          : openerState === "playing"
            ? "speaking"
            : agentState === "speaking"
              ? "speaking"
              : agentState === "thinking"
                ? "thinking"
                : agentState === "listening"
                  ? "listening"
                  : "idle";

  const visibleSubtitle = openerState === "playing" ? openerText : subtitle;

  const statusText =
    connectionStatus === "error"
      ? "Tap the orb to try again"
      : connectionStatus === "disconnected"
        ? "Tap the orb to reconnect"
        : openerState === "pending" || connectionStatus === "connecting"
          ? "Eura is getting ready..."
          : agentState === "listening"
            ? "I'm listening..."
            : agentState === "thinking"
              ? "Let me think..."
              : agentState === "speaking"
                ? "Speaking..."
                : "Tap the orb when you're ready to end";

  return (
    <Animated.View
      entering={FadeIn.duration(450)}
      exiting={FadeOut.duration(500)}
      className="absolute inset-0 z-40"
      style={{ backgroundColor: colors.background }}
    >
      <ConstellationBackdrop variant="live" />
      <SafeAreaView className="flex-1 px-6">
        <View className="flex-1 items-center justify-center pb-20">
          <MiraOrb state={orbState} size="lg" onPress={onOrbPress} audioLevel={audioLevel} />

          <View className="relative h-28 w-full items-center justify-center mt-8">
            {visibleSubtitle ? (
              <Animated.View
                key={visibleSubtitle}
                entering={FadeIn.duration(150)}
                exiting={FadeOut.duration(150)}
                className="absolute items-center"
                style={{ left: 8, right: 8 }}
                pointerEvents="none"
                accessibilityLiveRegion="polite"
                accessibilityRole="text"
              >
                <View
                  className="rounded-xl px-4 py-2"
                  style={{ backgroundColor: colors.secondary + "D9", maxWidth: 560 }}
                >
                  <Text
                    className="text-center text-base leading-6"
                    style={{ color: colors.foreground }}
                  >
                    {visibleSubtitle}
                  </Text>
                </View>
              </Animated.View>
            ) : (
              <Animated.View entering={FadeIn.duration(180)} exiting={FadeOut.duration(120)}>
                {connectionStatus === "connecting" && (
                  <View className="items-center mb-2">
                    <HangerLoader size={20} color={colors.primary} />
                  </View>
                )}
                <Text
                  className="text-center text-sm"
                  style={{ color: colors.mutedForeground, opacity: 0.8 }}
                >
                  {statusText}
                </Text>
              </Animated.View>
            )}
          </View>

          {isMicPermissionDenied && (
            <Animated.View
              entering={FadeIn}
              className="absolute left-0 right-0 bottom-28 rounded-xl p-4"
              style={{ backgroundColor: withAlpha(colors.card, 0.96) }}
            >
              <Text className="text-center mb-3" style={{ color: colors.cardForeground }}>
                Eura needs microphone access to continue.
              </Text>
              <TouchableOpacity
                onPress={() => Linking.openSettings()}
                className="rounded-full py-3"
                style={{ backgroundColor: colors.primary }}
                accessibilityRole="button"
                accessibilityLabel="Open Settings to enable the microphone"
              >
                <Text
                  className="text-center font-semibold"
                  style={{ color: colors.primaryForeground }}
                >
                  Open Settings
                </Text>
              </TouchableOpacity>
            </Animated.View>
          )}

          {error && !isMicPermissionDenied && (
            <Animated.View
              entering={FadeIn}
              className="absolute left-0 right-0 bottom-32 rounded-xl p-4 bg-red-500/90"
            >
              <Text className="text-center text-white">{error}</Text>
            </Animated.View>
          )}
        </View>

        <View className="absolute bottom-8 left-0 right-0 flex-row items-center justify-center gap-6">
          {isSessionActive ? (
            <TouchableOpacity
              onPress={onToggleAudio}
              className="h-12 w-12 items-center justify-center rounded-full"
              style={{
                backgroundColor: isAudioEnabled
                  ? withAlpha(colors.foreground, 0.15)
                  : "rgba(239, 68, 68, 0.25)",
              }}
              accessibilityRole="button"
              accessibilityLabel={isAudioEnabled ? "Mute microphone" : "Unmute microphone"}
            >
              {isAudioEnabled ? (
                <Mic color={colors.foreground} size={22} />
              ) : (
                <MicOff color="#EF4444" size={22} />
              )}
            </TouchableOpacity>
          ) : (
            <View className="h-12 w-12" />
          )}

          <View className="h-12 w-20" />

          {connectionStatus === "connected" && isSidecarConnected ? (
            <TouchableOpacity
              onPress={onOpenCamera}
              className="h-12 w-12 items-center justify-center rounded-full"
              style={{ backgroundColor: withAlpha(colors.foreground, 0.15) }}
              accessibilityRole="button"
              accessibilityLabel="Show Eura something"
            >
              <CameraIcon color={colors.foreground} size={22} />
            </TouchableOpacity>
          ) : (
            <View className="h-12 w-12" />
          )}
        </View>

        {isShowingEura && (
          <Animated.View
            entering={FadeIn}
            exiting={FadeOut}
            className="absolute bottom-24 left-0 right-0 items-center"
          >
            <View
              className="flex-row items-center gap-2 rounded-full px-4 py-2"
              style={{ backgroundColor: withAlpha(colors.primary, 0.25) }}
            >
              <HangerLoader size={20} color={colors.primary} />
              <Text style={{ color: colors.foreground }}>Eura’s looking...</Text>
            </View>
          </Animated.View>
        )}
      </SafeAreaView>
    </Animated.View>
  );
}
