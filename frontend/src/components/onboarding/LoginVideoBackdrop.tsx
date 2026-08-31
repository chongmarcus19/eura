import React, { useEffect, useRef } from "react";
import { AccessibilityInfo, AppState, StyleSheet, View } from "react-native";
import { LinearGradient } from "expo-linear-gradient";
import { useVideoPlayer, VideoView } from "expo-video";
import { markOnboardingVisualReady } from "../../services/startupWarmup";

const LOGIN_VIDEO = require("../../../assets/login-video/eura-login-loop.mp4");

/**
 * Full-bleed, decorative video for the pre-auth welcome screen.
 *
 * It is bundled so the first impression never depends on network state. The
 * player stays silent, pauses when the app backgrounds, and becomes a still
 * first frame when Reduce Motion is enabled.
 */
export function LoginVideoBackdrop() {
  const reduceMotionRef = useRef(true);
  const player = useVideoPlayer(LOGIN_VIDEO, (videoPlayer) => {
    videoPlayer.loop = true;
    videoPlayer.muted = true;
  });

  useEffect(() => {
    let mounted = true;

    const applyMotionPreference = (reduceMotion: boolean) => {
      if (!mounted) return;
      reduceMotionRef.current = reduceMotion;
      if (reduceMotion) {
        player.pause();
        player.currentTime = 0;
      } else if (AppState.currentState === "active") {
        player.play();
      }
    };

    AccessibilityInfo.isReduceMotionEnabled()
      .then(applyMotionPreference)
      .catch(() => applyMotionPreference(true));

    const motionSubscription = AccessibilityInfo.addEventListener(
      "reduceMotionChanged",
      applyMotionPreference,
    );
    const appStateSubscription = AppState.addEventListener("change", (state) => {
      if (!mounted) return;
      if (state === "active" && !reduceMotionRef.current) player.play();
      else player.pause();
    });

    return () => {
      mounted = false;
      motionSubscription.remove();
      appStateSubscription.remove();
      // useVideoPlayer owns the native player's lifecycle and disposes it when
      // this component unmounts. Calling pause() here races that disposal and
      // throws NativeSharedObjectNotFoundException during auth navigation.
    };
  }, [player]);

  return (
    <View
      pointerEvents="none"
      accessible={false}
      importantForAccessibility="no-hide-descendants"
      style={StyleSheet.absoluteFill}
    >
      <VideoView
        player={player}
        style={StyleSheet.absoluteFill}
        contentFit="cover"
        nativeControls={false}
        allowsVideoFrameAnalysis={false}
        onFirstFrameRender={markOnboardingVisualReady}
      />
      <LinearGradient
        colors={["rgba(8, 12, 10, 0.2)", "rgba(8, 12, 10, 0.32)", "rgba(8, 12, 10, 0.72)"]}
        locations={[0, 0.44, 1]}
        style={StyleSheet.absoluteFill}
      />
    </View>
  );
}
