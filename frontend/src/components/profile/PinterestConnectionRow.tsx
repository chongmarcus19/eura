import React, { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Linking, Modal, ScrollView, TouchableOpacity, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { Image } from "expo-image";
import { ChevronRight } from "lucide-react-native";
import Animated, {
  FadeIn,
  FadeOut,
  LinearTransition,
  useReducedMotion,
} from "react-native-reanimated";

import { AppText as Text } from "../ui/AppText";
import { HangerLoader } from "../ui/HangerLoader";
import * as pinterestService from "../../services/api/pinterest.service";
import type { Board } from "../../services/api/pinterest.service";
import { useTheme } from "../../theme/ThemeContext";
import { withAlpha } from "../../utils/withAlpha";

const MAX_BOARDS = 5;

/**
 * The whole Pinterest surface in settings — one row.
 *
 * This replaces the Taste Profile screen, which is temporarily decommissioned: the profile it
 * rendered (/style/profile) is not currently supported, so the page was showing a view of Eura's
 * taste model that nobody was maintaining. Pinterest EXTRACTION is untouched — `startOnboarding`
 * still kicks off the same backend scan, and Eura still benefits from the pins. What's gone is
 * the reader, not the writer.
 *
 * Connected state is deliberately still rendered even though there is nothing to browse. A
 * connected third-party account the user cannot see or revoke leaves account deletion as the only
 * way out, and that is the one thing a settings screen genuinely owes them.
 */
export function PinterestConnectionRow() {
  const { colors } = useTheme();
  const reduceMotion = useReducedMotion();
  const [isConnected, setIsConnected] = useState<boolean | null>(null);
  const [isConnecting, setIsConnecting] = useState(false);

  const [showBoardPicker, setShowBoardPicker] = useState(false);
  const [boards, setBoards] = useState<Board[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [loadingBoards, setLoadingBoards] = useState(false);

  const linkingSubRef = useRef<ReturnType<typeof Linking.addEventListener> | null>(null);

  const refreshStatus = useCallback(async () => {
    try {
      const status = await pinterestService.getPinterestStatus();
      setIsConnected(status.has_pinterest_data);
    } catch {
      setIsConnected(false);
    }
  }, []);

  useEffect(() => {
    refreshStatus();
    return () => {
      linkingSubRef.current?.remove();
      linkingSubRef.current = null;
    };
  }, [refreshStatus]);

  const handleConnect = useCallback(async () => {
    try {
      linkingSubRef.current?.remove();

      // The listener has to be attached BEFORE the browser opens, or a fast OAuth round-trip
      // lands the deep link with nobody home.
      linkingSubRef.current = Linking.addEventListener("url", async (event) => {
        if (!event.url.includes("pinterest")) return;
        linkingSubRef.current?.remove();
        linkingSubRef.current = null;
        setIsConnecting(false);

        if (event.url.includes("pinterest-error")) {
          Alert.alert("Pinterest", "Couldn't connect Pinterest. Please try again.");
          return;
        }

        setLoadingBoards(true);
        setShowBoardPicker(true);
        try {
          const fetched = await pinterestService.getBoards();
          setBoards(fetched);
          const preSelected = new Set<string>();
          for (const board of fetched) {
            if (board.fashion_confidence > 0.5 && preSelected.size < MAX_BOARDS) {
              preSelected.add(board.id);
            }
          }
          setSelectedIds(preSelected);
        } catch {
          setShowBoardPicker(false);
          Alert.alert("Pinterest", "Failed to load your Pinterest boards.");
        } finally {
          setLoadingBoards(false);
        }
      });

      setIsConnecting(true);
      await pinterestService.startPinterestAuth();
    } catch (error: any) {
      setIsConnecting(false);
      Alert.alert("Pinterest", error?.message || "Failed to open Pinterest authorization");
    }
  }, []);

  const toggleBoard = useCallback((boardId: string) => {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (next.has(boardId)) {
        next.delete(boardId);
      } else if (next.size < MAX_BOARDS) {
        next.add(boardId);
      }
      return next;
    });
  }, []);

  const handleAnalyze = useCallback(async () => {
    if (selectedIds.size === 0) return;
    setShowBoardPicker(false);
    try {
      // Fire-and-forget: the scan runs on the backend and Eura picks the signal up on her own.
      // Nothing here polls for it — with the profile page gone there is no view to refresh, and
      // the row is reporting the connection, not the scan.
      await pinterestService.startOnboarding(Array.from(selectedIds));
      await refreshStatus();
    } catch {
      Alert.alert("Pinterest", "Failed to start Pinterest analysis.");
    }
  }, [selectedIds, refreshStatus]);

  const handleDisconnect = useCallback(() => {
    Alert.alert(
      "Disconnect Pinterest",
      "This will remove all Pinterest style references. Upload references will be preserved.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Disconnect",
          style: "destructive",
          onPress: async () => {
            try {
              await pinterestService.disconnectPinterest();
              setIsConnected(false);
            } catch (error: any) {
              Alert.alert("Pinterest", error?.message || "Failed to disconnect");
            }
          },
        },
      ],
    );
  }, []);

  // Status is unknown on first paint; rendering "Not connected" then flipping would read as a
  // disconnection that never happened.
  if (isConnected === null) return null;

  return (
    <>
      <Animated.View
        key={isConnected ? "connected" : "disconnected"}
        entering={FadeIn.duration(reduceMotion ? 1 : 180)}
        exiting={FadeOut.duration(reduceMotion ? 1 : 120)}
        layout={LinearTransition.duration(reduceMotion ? 1 : 180)}
      >
        {isConnected ? (
          <View
            style={{ backgroundColor: colors.secondary }}
            className="flex-row items-center justify-between p-4 rounded-xl"
          >
            <View className="flex-1">
              <Text style={{ color: colors.foreground }} className="font-medium">
                Pinterest
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-sm mt-0.5">
                Connected
              </Text>
            </View>
            <TouchableOpacity
              onPress={handleDisconnect}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel="Disconnect Pinterest"
            >
              <Text style={{ color: colors.destructive }} className="font-medium text-sm">
                Disconnect
              </Text>
            </TouchableOpacity>
          </View>
        ) : (
          <TouchableOpacity
            onPress={handleConnect}
            disabled={isConnecting}
            style={{
              backgroundColor: withAlpha(colors.primary, 0.08),
              borderWidth: 1,
              borderColor: withAlpha(colors.primary, 0.19),
              opacity: isConnecting ? 0.6 : 1,
            }}
            className="flex-row items-center p-4 rounded-xl"
            accessibilityRole="button"
            accessibilityLabel="Connect Pinterest"
            accessibilityHint="Jumpstart your style profile from your pins"
            accessibilityState={{ disabled: isConnecting }}
          >
            <View className="flex-1">
              <Text style={{ color: colors.foreground }} className="font-medium">
                Connect Pinterest
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-sm mt-0.5">
                Jumpstart your style profile from your pins
              </Text>
            </View>
            <Animated.View
              key={isConnecting ? "connecting" : "ready"}
              entering={FadeIn.duration(reduceMotion ? 1 : 150)}
              exiting={FadeOut.duration(reduceMotion ? 1 : 100)}
            >
              {isConnecting ? (
                <HangerLoader size={20} color={colors.primary} />
              ) : (
                <ChevronRight size={20} color={colors.primary} />
              )}
            </Animated.View>
          </TouchableOpacity>
        )}
      </Animated.View>

      <Modal
        visible={showBoardPicker}
        animationType="slide"
        presentationStyle="pageSheet"
        onRequestClose={() => setShowBoardPicker(false)}
      >
        <View style={{ flex: 1, backgroundColor: colors.background }}>
          <SafeAreaView style={{ flex: 1 }} edges={["top", "bottom"]}>
            <View
              style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
              className="px-5 py-4"
            >
              <Text style={{ color: colors.foreground }} className="text-lg font-semibold">
                Pick your style boards
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-sm mt-1">
                Choose up to {MAX_BOARDS} boards for Eura to learn from.
              </Text>
            </View>

            <ScrollView className="flex-1 px-5 pt-5" showsVerticalScrollIndicator={false}>
              {loadingBoards ? (
                <View className="items-center py-12">
                  <HangerLoader size={48} color={colors.primary} />
                  <Text style={{ color: colors.mutedForeground }} className="mt-3">
                    Loading your boards...
                  </Text>
                </View>
              ) : boards.length === 0 ? (
                <View className="items-center py-12">
                  <Text
                    style={{ color: colors.mutedForeground }}
                    className="text-base text-center mb-4"
                  >
                    No boards found on your Pinterest account.
                  </Text>
                  <TouchableOpacity onPress={() => setShowBoardPicker(false)}>
                    <Text style={{ color: colors.primary }} className="font-medium">
                      Close
                    </Text>
                  </TouchableOpacity>
                </View>
              ) : (
                <>
                  <View className="flex-row flex-wrap justify-between mb-6">
                    {boards.map((board) => {
                      const selected = selectedIds.has(board.id);
                      return (
                        <TouchableOpacity
                          key={board.id}
                          onPress={() => toggleBoard(board.id)}
                          className="w-[48%] mb-3 rounded-2xl overflow-hidden"
                          style={{
                            borderWidth: 2,
                            borderColor: selected ? colors.primary : colors.border,
                          }}
                          accessibilityRole="button"
                          accessibilityLabel={board.name}
                          accessibilityState={{ selected }}
                        >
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
                            {selected && (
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

                  <TouchableOpacity
                    onPress={handleAnalyze}
                    disabled={selectedIds.size === 0}
                    className="rounded-full h-12 w-full items-center justify-center mb-8"
                    style={{
                      backgroundColor: colors.primary,
                      opacity: selectedIds.size > 0 ? 1 : 0.4,
                    }}
                    accessibilityRole="button"
                    accessibilityState={{ disabled: selectedIds.size === 0 }}
                  >
                    <Text
                      style={{ color: colors.primaryForeground }}
                      className="font-semibold text-base"
                    >
                      Continue with {selectedIds.size} board
                      {selectedIds.size !== 1 ? "s" : ""}
                    </Text>
                  </TouchableOpacity>
                </>
              )}
            </ScrollView>
          </SafeAreaView>
        </View>
      </Modal>
    </>
  );
}
