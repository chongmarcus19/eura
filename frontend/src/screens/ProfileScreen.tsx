import React, { useState, useEffect, useRef } from "react";
import {
  View,
  Text,
  ScrollView,
  TouchableOpacity,
  ActivityIndicator,
  RefreshControl,
  Alert,
  AppState,
  Linking,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useFocusEffect, useNavigation } from "@react-navigation/native";
import {
  Menu,
  ChevronRight,
  Sparkles,
  Archive,
  Mic,
  AlertCircle,
  LogOut,
  Palette,
} from "lucide-react-native";
import { Button } from "../components/ui/Button";
import { Switch } from "../components/ui/Switch";
import { useTheme } from "../theme/ThemeContext";
import { useSidebar } from "../navigation/RootNavigator";
import { useAuth } from "../contexts/AuthContext";
import * as pinterestService from "../services/api/pinterest.service";
import type { PinterestStatus } from "../services/api/pinterest.service";
import { getStyleSummary, getUserStats, type StyleSummary } from "../services/api/user.service";
import { onboardingService } from "../services/api/onboarding.service";
import type { OnboardingStatus } from "../services/api/types";
import { withAlpha } from "../utils/withAlpha";
import { FeatureFlags } from "../config/featureFlags";

export function ProfileScreen() {
  const { toggleTheme, colorScheme, colors } = useTheme();
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const { user, isLoading: authLoading, logout, refreshUser } = useAuth();
  const navigation = useNavigation<any>();
  const [voiceActivation, setVoiceActivation] = useState(true);
  const [notifications, setNotifications] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);

  // Stats state
  const [stats, setStats] = useState({ outfits: 0, items: 0 });
  const [statsLoading, setStatsLoading] = useState(true);

  // Style summary state
  const [styleSummary, setStyleSummary] = useState<StyleSummary | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(true);

  // Pinterest state
  const [pinterestStatus, setPinterestStatus] = useState<PinterestStatus | null>(null);
  const [pinterestLoading, setPinterestLoading] = useState(false);
  const pollIntervalRef = useRef<NodeJS.Timeout | null>(null);

  // Onboarding completion state
  const [onboardingStatus, setOnboardingStatus] = useState<OnboardingStatus | null>(null);

  useEffect(() => {
    setActiveScreen("Profile");
    fetchStats();
    fetchPinterestStatus();
    fetchStyleSummary();
    fetchOnboardingStatus();

    // Refresh when returning from browser (Pinterest OAuth)
    const appStateSub = AppState.addEventListener("change", (nextState) => {
      if (nextState === "active") {
        fetchPinterestStatus();
        fetchOnboardingStatus();
        fetchStyleSummary();
      }
    });

    // Cleanup polling on unmount
    return () => {
      appStateSub.remove();
      if (pollIntervalRef.current) {
        clearInterval(pollIntervalRef.current);
      }
    };
  }, []);

  // Start polling when sync is in progress
  useEffect(() => {
    if (pinterestStatus?.onboarding_status === "scanning") {
      startPinterestPolling();
    } else if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
      pollIntervalRef.current = null;
    }
  }, [pinterestStatus?.onboarding_status]);

  // Refresh stats and status when screen comes into focus (e.g., returning from closet/outfits)
  useFocusEffect(
    React.useCallback(() => {
      fetchStats();
      fetchPinterestStatus();
      fetchOnboardingStatus();
      // Style summary is expensive — only refetch on pull-to-refresh
      if (!styleSummary) fetchStyleSummary();
    }, []),
  );

  const fetchStats = async () => {
    try {
      setStatsLoading(true);
      const userStats = await getUserStats();
      setStats({
        items: userStats.totalItems,
        outfits: userStats.totalOutfits,
      });
    } catch (error) {
      console.error("Error fetching stats:", error);
    } finally {
      setStatsLoading(false);
    }
  };

  const fetchOnboardingStatus = async () => {
    try {
      const status = await onboardingService.getOnboardingStatus();
      setOnboardingStatus(status);
    } catch (error) {
      console.error("Error fetching onboarding status:", error);
    }
  };

  const fetchPinterestStatus = async () => {
    try {
      const status = await pinterestService.getPinterestStatus();
      setPinterestStatus(status);
    } catch (error) {
      console.error("Error fetching Pinterest status:", error);
    }
  };

  const startPinterestPolling = () => {
    // Clear any existing interval
    if (pollIntervalRef.current) {
      clearInterval(pollIntervalRef.current);
    }

    // Poll every 3 seconds
    const intervalId = setInterval(async () => {
      try {
        const status = await pinterestService.getPinterestStatus();
        setPinterestStatus(status);

        // Stop polling when sync is complete
        if (status.onboarding_status !== "scanning" && status.onboarding_completed) {
          clearInterval(intervalId);
          pollIntervalRef.current = null;
          // Refresh style summary with new Pinterest data
          await fetchStyleSummary();
        }
      } catch (error) {
        console.error("Error polling Pinterest status:", error);
      }
    }, 3000);

    pollIntervalRef.current = intervalId;

    // Safety: Stop polling after 2 minutes and force refresh status
    // This handles the case where sync fails but onboarding_status stays 'scanning'
    setTimeout(async () => {
      if (intervalId) {
        clearInterval(intervalId);
        pollIntervalRef.current = null;
        // Force refresh to get final state (success or stuck at scanning)
        await fetchPinterestStatus();
      }
    }, 120000);
  };

  const handleRefresh = async () => {
    setIsRefreshing(true);
    await Promise.all([refreshUser(), fetchStats(), fetchPinterestStatus(), fetchStyleSummary()]);
    setIsRefreshing(false);
  };

  const handleConnectPinterest = () => {
    // Navigate to TasteProfile which handles the full OAuth + board picker flow
    (navigation as any).navigate("TasteProfile", { autoConnect: true });
  };

  const handleDisconnectPinterest = async () => {
    Alert.alert(
      "Disconnect Pinterest",
      "Are you sure you want to remove Pinterest data from your style profile?",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Disconnect",
          style: "destructive",
          onPress: async () => {
            try {
              setPinterestLoading(true);
              const result = await pinterestService.disconnectPinterest();
              Alert.alert("Success", result.message);
              await fetchPinterestStatus(); // Refresh status
              await fetchStyleSummary(); // Refresh style summary
            } catch (error: any) {
              console.error("Error disconnecting Pinterest:", error);
              Alert.alert("Error", error.message || "Failed to disconnect Pinterest");
            } finally {
              setPinterestLoading(false);
            }
          },
        },
      ],
    );
  };

  const handleLogout = async () => {
    await logout();
    // Navigation to login screen would happen automatically via AuthContext
  };

  const darkMode = colorScheme === "dark";

  const handleDarkModeToggle = (value: boolean) => {
    toggleTheme();
  };

  // Get user initials for avatar
  const getInitials = () => {
    if (!user?.name) return "U";
    const parts = user.name.split(" ");
    if (parts.length >= 2) {
      return (parts[0][0] + parts[1][0]).toUpperCase();
    }
    return parts[0][0].toUpperCase();
  };

  // Fetch comprehensive style summary
  const fetchStyleSummary = async () => {
    try {
      setSummaryLoading(true);
      const summary = await getStyleSummary();
      setStyleSummary(summary);
    } catch (error) {
      console.error("[ProfileScreen] ❌ Error fetching style summary:", error);
      // Keep null state, UI will show loading/fallback
    } finally {
      setSummaryLoading(false);
    }
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView className="flex-1">
        {/* Header */}
        <View
          style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
          className="px-4 py-3"
        >
          <View className="flex-row items-center justify-between">
            <TouchableOpacity
              onPress={() => setSidebarVisible(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
              accessibilityRole="button"
              accessibilityLabel="Open navigation menu"
            >
              <Menu color={colors.foreground} size={24} />
            </TouchableOpacity>
            <Text
              style={{ color: colors.foreground }}
              className="text-xl font-semibold"
              accessibilityRole="header"
            >
              Profile
            </Text>
            <View className="w-10" />
          </View>
        </View>

        <ScrollView
          className="flex-1"
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={isRefreshing}
              onRefresh={handleRefresh}
              tintColor={colors.primary}
            />
          }
        >
          {/* Profile Header */}
          <View className="relative">
            <View style={{ backgroundColor: colors.primary }} className="h-32" />
            <View className="absolute -bottom-12 left-0 right-0 items-center">
              <View
                style={{
                  backgroundColor: colors.primary,
                  borderColor: colors.background,
                }}
                className="w-24 h-24 rounded-full border-4 items-center justify-center"
              >
                <Text
                  style={{ color: colors.primaryForeground }}
                  className="text-2xl font-semibold"
                >
                  {getInitials()}
                </Text>
              </View>
            </View>
          </View>

          <View className="mt-16 px-6">
            <Text
              style={{ color: colors.foreground }}
              className="text-center text-xl font-semibold mb-1"
            >
              {user?.name || "Guest User"}
            </Text>
            <Text style={{ color: colors.mutedForeground }} className="text-center mb-6">
              {user?.email || "Fashion Enthusiast"}
            </Text>

            {/* Stats */}
            <View className="flex-row gap-4 mb-8">
              <View
                style={{
                  backgroundColor: withAlpha(colors.primary, 0.13),
                  borderWidth: 1,
                  borderColor: withAlpha(colors.primary, 0.25),
                }}
                className="flex-1 text-center p-5 rounded-2xl"
              >
                {statsLoading ? (
                  <ActivityIndicator size="small" color={colors.primary} />
                ) : (
                  <Text
                    style={{ color: colors.foreground }}
                    className="text-2xl font-semibold mb-1 text-center"
                  >
                    {stats.outfits}
                  </Text>
                )}
                <View className="flex-row items-center justify-center gap-1">
                  <Sparkles size={16} color={colors.foreground} />
                  <Text style={{ color: colors.mutedForeground }}>Outfits</Text>
                </View>
              </View>
              <View
                style={{
                  backgroundColor: withAlpha(colors.primary, 0.13),
                  borderWidth: 1,
                  borderColor: withAlpha(colors.primary, 0.25),
                }}
                className="flex-1 text-center p-5 rounded-2xl"
              >
                {statsLoading ? (
                  <ActivityIndicator size="small" color={colors.primary} />
                ) : (
                  <Text
                    style={{ color: colors.foreground }}
                    className="text-2xl font-semibold mb-1 text-center"
                  >
                    {stats.items}
                  </Text>
                )}
                <View className="flex-row items-center justify-center gap-1">
                  <Archive size={16} color={colors.foreground} />
                  <Text style={{ color: colors.mutedForeground }}>Items</Text>
                </View>
              </View>
            </View>

            {/* Style Summary */}
            <View
              style={{
                backgroundColor: withAlpha(colors.primary, 0.13),
                borderWidth: 1,
                borderColor: withAlpha(colors.primary, 0.25),
              }}
              className="mb-8 p-5 rounded-2xl"
            >
              <View className="flex-row items-center justify-between mb-2">
                <Text style={{ color: colors.foreground }} className="font-semibold">
                  Style Summary
                </Text>
                {styleSummary && styleSummary.pinterestPins > 0 && (
                  <Text style={{ color: colors.primary }} className="text-sm font-medium">
                    {styleSummary.pinterestPins} pins analyzed
                  </Text>
                )}
              </View>
              {summaryLoading ? (
                <View className="flex-row items-center gap-2">
                  <ActivityIndicator size="small" color={colors.primary} />
                  <Text style={{ color: colors.mutedForeground }}>
                    Loading your style profile...
                  </Text>
                </View>
              ) : (
                <Text style={{ color: colors.mutedForeground }}>
                  {styleSummary?.summary ||
                    "Start building your style profile by connecting Pinterest, adding items to your closet, or saving outfits!"}
                </Text>
              )}
            </View>

            {/* Complete Your Profile Prompts */}
            {onboardingStatus &&
              (!onboardingStatus.steps.color_palette.completed ||
                !onboardingStatus.steps.pinterest.completed) && (
                <View className="mb-6">
                  <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                    Complete Your Profile
                  </Text>
                  <View className="gap-2">
                    {!onboardingStatus?.steps.color_palette.completed && (
                      <TouchableOpacity
                        onPress={() => navigation.navigate("ColorPalette")}
                        style={{
                          backgroundColor: withAlpha(colors.primary, 0.08),
                          borderWidth: 1,
                          borderColor: withAlpha(colors.primary, 0.19),
                        }}
                        className="flex-row items-center p-4 rounded-xl"
                        accessibilityRole="button"
                        accessibilityLabel="Add your color palette"
                        accessibilityHint="Get better color recommendations"
                      >
                        <View className="flex-1">
                          <Text style={{ color: colors.foreground }} className="font-medium">
                            Add your color palette
                          </Text>
                          <Text
                            style={{ color: colors.mutedForeground }}
                            className="text-sm mt-0.5"
                          >
                            Get better color recommendations
                          </Text>
                        </View>
                        <ChevronRight size={20} color={colors.primary} />
                      </TouchableOpacity>
                    )}
                    {!onboardingStatus?.steps.pinterest.completed && (
                      <TouchableOpacity
                        onPress={handleConnectPinterest}
                        style={{
                          backgroundColor: withAlpha(colors.primary, 0.08),
                          borderWidth: 1,
                          borderColor: withAlpha(colors.primary, 0.19),
                        }}
                        className="flex-row items-center p-4 rounded-xl"
                        accessibilityRole="button"
                        accessibilityLabel="Connect Pinterest"
                        accessibilityHint="Jumpstart your style profile from your pins"
                      >
                        <View className="flex-1">
                          <Text style={{ color: colors.foreground }} className="font-medium">
                            Connect Pinterest
                          </Text>
                          <Text
                            style={{ color: colors.mutedForeground }}
                            className="text-sm mt-0.5"
                          >
                            Jumpstart your style profile from your pins
                          </Text>
                        </View>
                        <ChevronRight size={20} color={colors.primary} />
                      </TouchableOpacity>
                    )}
                  </View>
                </View>
              )}

            {/* Color Palette — show update option when already completed */}
            {onboardingStatus?.steps.color_palette.completed && (
              <View className="mb-6">
                <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                  Your Color Palette
                </Text>
                <TouchableOpacity
                  onPress={() => navigation.navigate("ColorPalette")}
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center p-4 rounded-xl"
                  accessibilityRole="button"
                  accessibilityLabel="Update Color Analysis"
                  accessibilityHint="Retake your selfie for more accurate results"
                >
                  <View
                    style={{ backgroundColor: withAlpha(colors.primary, 0.13) }}
                    className="p-2 rounded-lg mr-3"
                  >
                    <Palette size={18} color={colors.primary} />
                  </View>
                  <View className="flex-1">
                    <Text style={{ color: colors.foreground }} className="font-medium">
                      Update Color Analysis
                    </Text>
                    <Text style={{ color: colors.mutedForeground }} className="text-sm mt-0.5">
                      Retake your selfie for more accurate results
                    </Text>
                  </View>
                  <ChevronRight size={20} color={colors.mutedForeground} />
                </TouchableOpacity>
              </View>
            )}

            {/* App Settings */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                App Settings
              </Text>
              <View className="gap-2">
                <View
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">
                    Dark Mode
                  </Text>
                  <Switch value={darkMode} onValueChange={handleDarkModeToggle} />
                </View>
                {FeatureFlags.ENABLE_NOTIFICATIONS && (
                  <View
                    style={{ backgroundColor: colors.secondary }}
                    className="flex-row items-center justify-between p-4 rounded-xl"
                  >
                    <Text style={{ color: colors.foreground }} className="font-medium">
                      Notifications
                    </Text>
                    <Switch value={notifications} onValueChange={setNotifications} />
                  </View>
                )}
              </View>
            </View>

            {FeatureFlags.ENABLE_VOICE_ACTIVATION && (
              <View className="mb-6">
                <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                  AI Features
                </Text>
                <View className="gap-2">
                  <View
                    style={{
                      backgroundColor: withAlpha(colors.primary, 0.13),
                      borderWidth: 1,
                      borderColor: withAlpha(colors.primary, 0.25),
                    }}
                    className="p-4 rounded-xl"
                  >
                    <View className="flex-row items-center justify-between">
                      <View className="flex-row items-center gap-3 flex-1">
                        <Mic size={20} color={colors.primary} />
                        <View className="flex-1">
                          <Text style={{ color: colors.foreground }} className="font-medium">
                            Voice Activation
                          </Text>
                          <Text style={{ color: colors.mutedForeground }} className="text-sm">
                            Say "Hey Eura" to activate
                          </Text>
                        </View>
                      </View>
                      <Switch value={voiceActivation} onValueChange={setVoiceActivation} />
                    </View>
                  </View>
                </View>
              </View>
            )}

            {/* Pinterest Integration */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                Pinterest Style Sync
              </Text>
              {pinterestStatus?.has_pinterest_data ? (
                <TouchableOpacity
                  onPress={() => navigation.navigate("TasteProfile")}
                  activeOpacity={0.7}
                  style={{
                    backgroundColor: withAlpha(colors.primary, 0.13),
                    borderWidth: 1,
                    borderColor: withAlpha(colors.primary, 0.25),
                  }}
                  className="p-4 rounded-xl"
                  accessibilityRole="button"
                  accessibilityLabel="Pinterest Connected"
                  accessibilityHint="View your taste profile"
                >
                  <View className="flex-row items-center justify-between">
                    <View className="flex-1">
                      <Text style={{ color: colors.foreground }} className="font-medium mb-1">
                        Pinterest Connected
                      </Text>
                      {pinterestStatus.onboarding_status === "scanning" ? (
                        <View className="flex-row items-center">
                          <ActivityIndicator
                            size="small"
                            color={colors.primary}
                            style={{ marginRight: 8 }}
                          />
                          <Text style={{ color: colors.mutedForeground }} className="text-sm">
                            Analyzing your style...
                          </Text>
                        </View>
                      ) : (
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">
                          {pinterestStatus.pins_scanned_count > 0
                            ? `${pinterestStatus.pins_scanned_count} pins analyzed`
                            : "Connected — tap to manage"}
                        </Text>
                      )}
                    </View>
                    <ChevronRight size={20} color={colors.primary} />
                  </View>
                </TouchableOpacity>
              ) : (
                <View
                  style={{
                    backgroundColor: colors.secondary,
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                  className="p-4 rounded-xl"
                >
                  <View className="flex-row items-center mb-3">
                    <View className="flex-1">
                      <Text style={{ color: colors.foreground }} className="font-medium mb-1">
                        Connect Pinterest
                      </Text>
                      <Text style={{ color: colors.mutedForeground }} className="text-sm">
                        Sync your pins to enhance Eura's understanding of your style
                      </Text>
                    </View>
                  </View>
                  <TouchableOpacity
                    onPress={handleConnectPinterest}
                    disabled={pinterestLoading}
                    style={{
                      backgroundColor: colors.primary,
                      opacity: pinterestLoading ? 0.5 : 1,
                    }}
                    className="rounded-lg py-3 items-center"
                    accessibilityRole="button"
                    accessibilityLabel="Connect Pinterest"
                    accessibilityState={{ disabled: pinterestLoading }}
                  >
                    {pinterestLoading ? (
                      <ActivityIndicator size="small" color={colors.primaryForeground} />
                    ) : (
                      <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                        Connect Pinterest
                      </Text>
                    )}
                  </TouchableOpacity>
                </View>
              )}
            </View>

            {/* Privacy */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                Privacy
              </Text>
              <View className="gap-2">
                <TouchableOpacity
                  onPress={() =>
                    Alert.alert("Coming Soon", "Data management is coming in a future update.")
                  }
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                  accessibilityRole="button"
                  accessibilityLabel="Manage Data"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">
                    Manage Data
                  </Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
                <TouchableOpacity
                  onPress={() =>
                    Linking.openSettings().catch(() =>
                      Alert.alert("Error", "Unable to open device settings."),
                    )
                  }
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                  accessibilityRole="button"
                  accessibilityLabel="Camera and Microphone permissions"
                  accessibilityHint="Opens device settings"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">
                    Camera & Microphone
                  </Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
              </View>
            </View>

            {/* Edit Profile Button */}
            <TouchableOpacity
              onPress={() =>
                Alert.alert("Coming Soon", "Profile editing is coming in a future update.")
              }
              style={{ backgroundColor: colors.primary }}
              className="w-full rounded-full h-12 mb-4 items-center justify-center"
              accessibilityRole="button"
              accessibilityLabel="Edit Profile"
            >
              <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                Edit Profile
              </Text>
            </TouchableOpacity>

            {/* Logout Button */}
            {user && (
              <TouchableOpacity
                onPress={handleLogout}
                style={{
                  backgroundColor: colors.secondary,
                  borderWidth: 1,
                  borderColor: colors.destructive,
                }}
                className="w-full rounded-full h-12 mb-8 items-center justify-center flex-row gap-2"
                accessibilityRole="button"
                accessibilityLabel="Log Out"
              >
                <LogOut size={18} color={colors.destructive} />
                <Text style={{ color: colors.destructive }} className="font-semibold">
                  Log Out
                </Text>
              </TouchableOpacity>
            )}
          </View>
        </ScrollView>
      </SafeAreaView>
    </View>
  );
}
