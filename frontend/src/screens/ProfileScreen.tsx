import { AppText as Text } from "../components/ui/AppText";
import React, { useState, useEffect } from "react";
import { View, ScrollView, TouchableOpacity, RefreshControl, Alert } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { LogOut, Trash2 } from "lucide-react-native";
import { Switch } from "../components/ui/Switch";
import { useTheme } from "../theme/ThemeContext";
import { useSidebar } from "../contexts/SidebarContext";
import { useAuth } from "../contexts/AuthContext";
import { PinterestConnectionRow } from "../components/profile/PinterestConnectionRow";
import { WeatherLocationRow } from "../components/profile/WeatherLocationRow";
import { ConstellationBackdrop } from "../components/ui/ConstellationBackdrop";

export function ProfileScreen() {
  const { toggleTheme, colorScheme, colors } = useTheme();
  const { setActiveScreen } = useSidebar();
  const { user, logout, deleteAccount, refreshUser } = useAuth();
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
          <View
            style={{ backgroundColor: colors.primary, position: "relative", overflow: "hidden" }}
            className="h-24"
          >
            <ConstellationBackdrop variant="profileHero" onSolid />
          </View>

          <View className="px-6 pt-5">
            {/* Account identity stays compact: it confirms which private account
                is active without implying a public/social profile. */}
            <View className="mb-8">
              <Text style={{ color: colors.foreground }} className="text-xl font-semibold">
                {user?.name || "Guest User"}
              </Text>
              {user?.email ? (
                <Text style={{ color: colors.mutedForeground }} className="mt-1 text-sm">
                  {user.email}
                </Text>
              ) : null}
            </View>

            {/* App Settings */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                App Settings
              </Text>
              <View className="gap-2">
                <PinterestConnectionRow />
                <WeatherLocationRow />
                {/* <FeedbackRow /> — held until feedback has somewhere to land.
                    The sheet promises "Stay tuned for future updates" and nobody
                    is watching the table yet, so the row stays out of Settings
                    until a Slack webhook or the Twilio outbound text is wired.
                    Re-add this line and set EURA_FEEDBACK_CAPTURE=1 together. */}
                <View
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">
                    Dark Mode
                  </Text>
                  <Switch value={darkMode} onValueChange={handleDarkModeToggle} />
                </View>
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
