import { AppText as Text } from "../components/ui/AppText";
import React, { useState, useEffect } from "react";
import { View, ScrollView, TouchableOpacity, RefreshControl, Alert } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { LogOut, Trash2 } from "lucide-react-native";
import { Switch } from "../components/ui/Switch";
import { useTheme } from "../theme/ThemeContext";
import { useSidebar } from "../contexts/SidebarContext";
import { useAuth } from "../contexts/AuthContext";
import { FeatureFlags } from "../config/featureFlags";
import { ConstellationBackdrop } from "../components/ui/ConstellationBackdrop";
import { PinterestConnectionRow } from "../components/profile/PinterestConnectionRow";
import { WeatherLocationRow } from "../components/profile/WeatherLocationRow";

export function ProfileScreen() {
  const { toggleTheme, colorScheme, colors } = useTheme();
  const { setActiveScreen } = useSidebar();
  const { user, logout, deleteAccount, refreshUser } = useAuth();
  const [notifications, setNotifications] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [isDeletingAccount, setIsDeletingAccount] = useState(false);

  useEffect(() => {
    setActiveScreen("Profile");
  }, []);

  // Onboarding status was fetched here only to decide whether to show the Pinterest prompt, and
  // an AppState listener re-fetched it on return from the OAuth browser. PinterestConnectionRow
  // owns both concerns now, so neither is this screen's business.
  const handleRefresh = async () => {
    setIsRefreshing(true);
    await refreshUser();
    setIsRefreshing(false);
  };

  const handleLogout = async () => {
    await logout();
    // Navigation to login screen would happen automatically via AuthContext
  };

  const handleDeleteAccount = () => {
    Alert.alert(
      "Delete Account?",
      "This permanently deletes your profile, style data, and conversation history. This cannot be undone.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Delete Account",
          style: "destructive",
          onPress: async () => {
            try {
              setIsDeletingAccount(true);
              await deleteAccount();
            } catch (error: any) {
              Alert.alert("Unable to Delete Account", error.message || "Please try again.");
            } finally {
              setIsDeletingAccount(false);
            }
          },
        },
      ],
    );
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

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView edges={["top", "left", "right"]} className="flex-1">
        {/* Header */}
        <View
          style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
          className="px-4 py-3"
        >
          <View className="flex-row items-center justify-between">
            <View className="w-10" />
            <Text
              style={{ color: colors.foreground }}
              className="font-display text-xl"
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
          contentContainerStyle={{ paddingBottom: 0 }}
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
            <View
              style={{ backgroundColor: colors.primary, position: "relative", overflow: "hidden" }}
              className="h-32"
            >
              <ConstellationBackdrop variant="profileHero" onSolid />
            </View>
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
              className="text-center text-xl font-semibold mb-6"
            >
              {user?.name || "Guest User"}
            </Text>

            {/* App Settings */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                App Settings
              </Text>
              <View className="gap-2">
                <PinterestConnectionRow />
                <WeatherLocationRow />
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

            {/* Privacy */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                Privacy
              </Text>
              <View className="gap-2">
                <TouchableOpacity
                  onPress={handleDeleteAccount}
                  disabled={isDeletingAccount}
                  style={{
                    backgroundColor: colors.secondary,
                    borderWidth: 1,
                    borderColor: colors.destructive,
                    opacity: isDeletingAccount ? 0.5 : 1,
                  }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                  accessibilityRole="button"
                  accessibilityLabel="Delete Account"
                  accessibilityHint="Permanently deletes your account and data"
                  accessibilityState={{ disabled: isDeletingAccount }}
                >
                  <View className="flex-row items-center gap-2">
                    <Trash2 size={18} color={colors.destructive} />
                    <Text style={{ color: colors.destructive }} className="font-medium">
                      {isDeletingAccount ? "Deleting Account..." : "Delete Account"}
                    </Text>
                  </View>
                </TouchableOpacity>
              </View>
            </View>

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
