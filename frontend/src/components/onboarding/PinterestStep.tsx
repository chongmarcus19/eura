import { AppText as Text } from "../ui/AppText";
import React, { useState, useEffect, useRef, useCallback } from "react";
import { View, TouchableOpacity } from "react-native";
import { Image } from "expo-image";
import { ScrollView } from "react-native";
import Animated, { FadeIn, FadeInDown } from "react-native-reanimated";
import * as pinterestService from "../../services/api/pinterest.service";
import type { Board } from "../../services/api/pinterest.service";
import { useTheme } from "../../theme/ThemeContext";
import { HangerLoader } from "../ui/HangerLoader";

interface PinterestStepProps {
  onComplete: () => void;
  onSkip: () => void;
}

type SubStep = "connect" | "boards";

const MAX_BOARDS = 5;

export function PinterestStep({ onComplete, onSkip }: PinterestStepProps) {
  // NOTE: there is no general-purpose analytics sink in the app — the only
  // trackEvent() is mart-scoped (product_id required, posts to
  // /mart/events/batch). A real sink needs a backend endpoint, which is out of
  // scope here, so this is a structured, greppable log for now. Skip rate must
  // be readable before TestFlight ships; see follow-up.
  const handleSkip = useCallback(() => {
    console.log(JSON.stringify({ event: "onboarding_pinterest_skipped", beat: 4 }));
    onSkip();
  }, [onSkip]);

  const { colors } = useTheme();
  const [subStep, setSubStep] = useState<SubStep>("connect");
  const [isConnecting, setIsConnecting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Board selection state
  const [boards, setBoards] = useState<Board[]>([]);
  const [selectedBoardIds, setSelectedBoardIds] = useState<Set<string>>(new Set());
  const [loadingBoards, setLoadingBoards] = useState(false);

  // Timer refs for waitForConnection cleanup
  const connectionPollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const connectionTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // On mount: check if onboarding already completed or is in progress
  useEffect(() => {
    checkExistingStatus();
    return () => {
      if (connectionPollRef.current) clearInterval(connectionPollRef.current);
      if (connectionTimeoutRef.current) clearTimeout(connectionTimeoutRef.current);
    };
  }, []);

  const checkExistingStatus = async () => {
    try {
      const status = await pinterestService.getPinterestStatus();

      if (status.onboarding_completed || status.onboarding_status === "scanning") {
        // Already done or scan in progress — proceed immediately
        onComplete();
        return;
      }

      if (status.has_pinterest_data && status.onboarding_status === "pending") {
        // Connected but hasn't started scan — go to board selection
        await loadBoards();
        setSubStep("boards");
      }
    } catch {
      // Not connected, start from connect step
    }
  };

  // ── Connect step ──────────────────────────────────────────────

  const handleConnect = async () => {
    setIsConnecting(true);
    setError(null);
    try {
      await pinterestService.startPinterestAuth();
      // After OAuth redirect, user returns via deep link.
      // We poll status to detect when callback has stored the token.
      waitForConnection();
    } catch (err: any) {
      setError(err.message || "Failed to connect. Please try again.");
      setIsConnecting(false);
    }
  };

  const waitForConnection = () => {
    // Poll status until pinterest connection appears
    connectionPollRef.current = setInterval(async () => {
      try {
        const status = await pinterestService.getPinterestStatus();
        if (status.has_pinterest_data) {
          if (connectionPollRef.current) clearInterval(connectionPollRef.current);
          setIsConnecting(false);
          await loadBoards();
          setSubStep("boards");
        }
      } catch {
        // keep polling
      }
    }, 2000);

    // Safety timeout: 2 minutes. Say something — dropping silently out of the
    // spinner reads as a hang, and this sits inside a ~40 second onboarding.
    connectionTimeoutRef.current = setTimeout(() => {
      if (connectionPollRef.current) clearInterval(connectionPollRef.current);
      setIsConnecting(false);
      setError("That took too long. Try again, or skip — you can connect later.");
    }, 120000);
  };

  // ── Board selection step ──────────────────────────────────────

  const loadBoards = async () => {
    setLoadingBoards(true);
    try {
      const fetchedBoards = await pinterestService.getBoards();
      setBoards(fetchedBoards);

      // Pre-select boards with high fashion confidence
      const preSelected = new Set<string>();
      for (const board of fetchedBoards) {
        if (board.fashion_confidence > 0.5 && preSelected.size < MAX_BOARDS) {
          preSelected.add(board.id);
        }
      }
      setSelectedBoardIds(preSelected);
    } catch (err: any) {
      setError(err.message || "Failed to load boards.");
    } finally {
      setLoadingBoards(false);
    }
  };

  const toggleBoard = (boardId: string) => {
    setSelectedBoardIds((prev) => {
      const next = new Set(prev);
      if (next.has(boardId)) {
        next.delete(boardId);
      } else if (next.size < MAX_BOARDS) {
        next.add(boardId);
      }
      return next;
    });
  };

  const handleStartScan = async () => {
    if (selectedBoardIds.size === 0) return;
    setError(null);

    try {
      await pinterestService.startOnboarding(Array.from(selectedBoardIds));
      // Scan runs in background (202) — proceed immediately, don't wait
      onComplete();
    } catch (err: any) {
      setError(err.message || "Failed to start scan.");
    }
  };

  // ═══════════════════════════════════════════════════════════════
  // RENDER
  // ═══════════════════════════════════════════════════════════════

  // ── Step: Connect ─────────────────────────────────────────────
  if (subStep === "connect") {
    return (
      <ScrollView className="flex-1 px-6 pt-8" contentContainerStyle={{ flexGrow: 1 }}>
        <Animated.View entering={FadeIn.duration(500)}>
          <Text style={{ color: colors.foreground }} className="font-display text-3xl mb-2">
            Jumpstart your style profile
          </Text>
          <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-base mb-8">
            Connect Pinterest so Eura can learn your style from your pins and boards.
          </Text>

          <Animated.View entering={FadeInDown.delay(200).duration(400)}>
            <TouchableOpacity
              onPress={handleConnect}
              disabled={isConnecting}
              className="rounded-2xl p-6 items-center mb-6"
              style={{ backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border }}
            >
              <View
                className="w-16 h-16 rounded-full items-center justify-center mb-4"
                style={{ backgroundColor: "rgba(230, 0, 35, 0.1)" }}
              >
                <Text className="text-2xl font-bold" style={{ color: "#E60023" }}>
                  P
                </Text>
              </View>
              {isConnecting ? (
                <HangerLoader size={20} color="#E60023" />
              ) : (
                <>
                  <Text style={{ color: colors.foreground }} className="text-lg font-semibold mb-1">
                    Connect Pinterest
                  </Text>
                  <Text
                    style={{ color: colors.mutedForeground, opacity: 0.6 }}
                    className="text-sm text-center"
                  >
                    We'll analyze your style from your saved pins
                  </Text>
                </>
              )}
            </TouchableOpacity>
          </Animated.View>

          {error && (
            <View className="bg-red-50 rounded-2xl p-4 mb-4">
              <Text className="text-sm text-red-600">{error}</Text>
            </View>
          )}

          {/* Peer-weight with Connect, not a buried tail link. Skipping costs no
              data — the flow past here is identical — so offering it quietly
              would be dishonest about a genuinely free choice. */}
          <TouchableOpacity
            onPress={handleSkip}
            className="w-full rounded-full h-12 items-center justify-center mb-3"
            style={{ borderWidth: 1, borderColor: colors.border }}
            activeOpacity={0.7}
            accessibilityRole="button"
            accessibilityLabel="Skip connecting Pinterest"
          >
            <Text style={{ color: colors.foreground }} className="font-semibold text-base">
              Skip for now
            </Text>
          </TouchableOpacity>

          <Text
            style={{ color: colors.mutedForeground, opacity: 0.5 }}
            className="text-sm text-center mb-4"
          >
            You can always connect later in your Profile
          </Text>
        </Animated.View>
      </ScrollView>
    );
  }

  // ── Step: Board Selection ─────────────────────────────────────
  if (subStep === "boards") {
    return (
      <ScrollView className="flex-1 px-6 pt-8" contentContainerStyle={{ flexGrow: 1 }}>
        <Animated.View entering={FadeIn.duration(500)}>
          <Text style={{ color: colors.foreground }} className="font-display text-2xl mb-1">
            Pick your style boards
          </Text>
          <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-base mb-6">
            Eura highlighted boards that look fashion-related. Select up to {MAX_BOARDS}.
          </Text>

          {loadingBoards ? (
            <View className="items-center py-12">
              <HangerLoader size={48} color={colors.primary} />
              <Text
                style={{ color: colors.mutedForeground, opacity: 0.6 }}
                className="text-sm mt-3"
              >
                Loading your boards...
              </Text>
            </View>
          ) : boards.length === 0 ? (
            <View className="items-center py-12">
              <Text
                style={{ color: colors.mutedForeground, opacity: 0.7 }}
                className="text-base text-center mb-4"
              >
                No boards found on your Pinterest account.
              </Text>
              <TouchableOpacity onPress={handleSkip}>
                <Text style={{ color: colors.primary }} className="font-medium">
                  Skip this step
                </Text>
              </TouchableOpacity>
            </View>
          ) : (
            <>
              {/* Board grid */}
              <View className="flex-row flex-wrap justify-between mb-6">
                {boards.map((board) => {
                  const isSelected = selectedBoardIds.has(board.id);
                  return (
                    <TouchableOpacity
                      key={board.id}
                      onPress={() => toggleBoard(board.id)}
                      className="w-[48%] mb-3 rounded-2xl overflow-hidden"
                      style={{
                        borderWidth: 2,
                        borderColor: isSelected ? colors.primary : colors.border,
                      }}
                    >
                      {/* Cover image or placeholder */}
                      <View
                        className="h-24 items-center justify-center"
                        style={{ backgroundColor: colors.secondary }}
                      >
                        {board.cover_image_url ? (
                          <Image
                            source={{ uri: board.cover_image_url }}
                            style={{ width: "100%", height: "100%" }}
                            contentFit="cover"
                          />
                        ) : (
                          <Text
                            style={{ color: colors.mutedForeground, opacity: 0.2 }}
                            className="text-3xl"
                          >
                            P
                          </Text>
                        )}
                        {/* Selection checkmark */}
                        {isSelected && (
                          <View
                            className="absolute top-2 right-2 w-6 h-6 rounded-full items-center justify-center"
                            style={{ backgroundColor: colors.primary }}
                          >
                            <Text
                              className="text-xs font-bold"
                              style={{ color: colors.primaryForeground }}
                            >
                              &#10003;
                            </Text>
                          </View>
                        )}
                      </View>
                      <View className="p-2">
                        <Text
                          style={{ color: colors.foreground }}
                          className="text-sm font-medium"
                          numberOfLines={1}
                        >
                          {board.name}
                        </Text>
                        <Text
                          style={{ color: colors.mutedForeground, opacity: 0.5 }}
                          className="text-xs"
                        >
                          {board.pin_count} pins
                        </Text>
                      </View>
                    </TouchableOpacity>
                  );
                })}
              </View>

              {error && (
                <View className="bg-red-50 rounded-2xl p-4 mb-4">
                  <Text className="text-sm text-red-600">{error}</Text>
                </View>
              )}

              {/* Analyze button */}
              <TouchableOpacity
                onPress={handleStartScan}
                disabled={selectedBoardIds.size === 0}
                className="rounded-full h-12 w-full items-center justify-center mb-4"
                style={{
                  backgroundColor: colors.primary,
                  opacity: selectedBoardIds.size > 0 ? 1 : 0.4,
                }}
              >
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="font-semibold text-base"
                >
                  Continue with {selectedBoardIds.size} board
                  {selectedBoardIds.size !== 1 ? "s" : ""}
                </Text>
              </TouchableOpacity>

              <TouchableOpacity onPress={handleSkip}>
                <Text
                  style={{ color: colors.mutedForeground, opacity: 0.6 }}
                  className="text-center mb-4"
                >
                  Skip for now
                </Text>
              </TouchableOpacity>
            </>
          )}
        </Animated.View>
      </ScrollView>
    );
  }

  return null;
}
