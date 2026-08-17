import React, { useState, useEffect } from "react";
import { SidebarContext } from "../contexts/SidebarContext";
import {
  createMaterialTopTabNavigator,
  type MaterialTopTabBarProps,
} from "@react-navigation/material-top-tabs";
import { createNativeStackNavigator } from "@react-navigation/native-stack";
import { View, ActivityIndicator, TouchableOpacity } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Sparkles, ShoppingBag, User } from "lucide-react-native";
import type { MainTabParamList, RootStackParamList } from "../types/navigation";
import { useTheme } from "../theme/ThemeContext";
import { useAuth } from "../contexts/AuthContext";
import { prefetchFeed } from "../services/api/mart.service";

// Import screens
import {
  LiveScreen,
  MartScreen,
  ProfileScreen,
  OnboardingScreen,
  TasteProfileScreen,
  ColorPaletteScreen,
} from "../screens";

const Tab = createMaterialTopTabNavigator<MainTabParamList>();
const Stack = createNativeStackNavigator<RootStackParamList>();

function IconTabBar({ state, descriptors, navigation }: MaterialTopTabBarProps) {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();

  return (
    <View
      style={{
        flexDirection: "row",
        alignItems: "center",
        justifyContent: "space-around",
        height: 56 + insets.bottom,
        paddingTop: 6,
        paddingBottom: Math.max(insets.bottom - 8, 12),
        backgroundColor: colors.background,
        borderTopColor: colors.border,
        borderTopWidth: 1,
      }}
    >
      {state.routes.map((route, index) => {
        const focused = state.index === index;
        const options = descriptors[route.key].options;
        const Icon = route.name === "Live" ? Sparkles : route.name === "Mart" ? ShoppingBag : User;
        const color = focused ? colors.primary : colors.mutedForeground;

        const onPress = () => {
          const event = navigation.emit({
            type: "tabPress",
            target: route.key,
            canPreventDefault: true,
          });
          if (!focused && !event.defaultPrevented) navigation.navigate(route.name);
        };

        return (
          <TouchableOpacity
            key={route.key}
            onPress={onPress}
            onLongPress={() => navigation.emit({ type: "tabLongPress", target: route.key })}
            accessibilityRole="button"
            accessibilityLabel={options.tabBarAccessibilityLabel ?? options.title ?? route.name}
            accessibilityState={{ selected: focused }}
            style={{ flex: 1, alignItems: "center", justifyContent: "center", height: 44 }}
          >
            <Icon color={color} size={26} strokeWidth={focused ? 2.5 : 2.25} />
          </TouchableOpacity>
        );
      })}
    </View>
  );
}

function MainNavigator() {
  const [activeScreen, setActiveScreen] = useState("Live");
  const [martGap, setMartGap] = useState<{ label: string; examples: string } | null>(null);

  return (
    <SidebarContext.Provider
      value={{
        // Retained temporarily for Mart's contextual shopping handoff. Navigation now lives in
        // the visible tab bar rather than the sidebar.
        sidebarVisible: false,
        setSidebarVisible: () => {},
        activeScreen,
        setActiveScreen,
        navigation: { navigate: () => {} },
        martGap,
        setMartGap,
      }}
    >
      <View style={{ flex: 1 }}>
        <Tab.Navigator
          initialRouteName="Live"
          tabBarPosition="bottom"
          tabBar={(props) => <IconTabBar {...props} />}
          screenOptions={({ route }) => ({
            headerShown: false,
            tabBarAccessibilityLabel: route.name === "Live" ? "Eura" : route.name,
            swipeEnabled: true,
            animationEnabled: true,
            lazy: true,
          })}
        >
          <Tab.Screen
            name="Profile"
            listeners={{ focus: () => setActiveScreen("Profile") }}
            component={ProfileScreen}
          />
          <Tab.Screen
            name="Live"
            options={{ title: "Eura" }}
            listeners={{ focus: () => setActiveScreen("Live") }}
            component={LiveScreen}
          />
          <Tab.Screen
            name="Mart"
            options={{ title: "Eura Mart" }}
            listeners={{ focus: () => setActiveScreen("Mart") }}
            component={MartScreen}
          />
        </Tab.Navigator>
      </View>
    </SidebarContext.Provider>
  );
}

export function RootNavigator() {
  const { isAuthenticated, isLoading, hasCompletedOnboarding } = useAuth();
  const { colors } = useTheme();

  // Prefetch mart feed images in the background once authenticated
  useEffect(() => {
    if (isAuthenticated && hasCompletedOnboarding) {
      prefetchFeed();
    }
  }, [isAuthenticated, hasCompletedOnboarding]);

  // Show loading screen while checking auth status
  if (isLoading) {
    return (
      <View
        style={{
          flex: 1,
          justifyContent: "center",
          alignItems: "center",
          backgroundColor: colors.background,
        }}
      >
        <ActivityIndicator size="large" color={colors.primary} />
      </View>
    );
  }

  // Determine initial route: show onboarding if not authenticated OR if authenticated but hasn't completed onboarding
  const initialRoute = isAuthenticated && hasCompletedOnboarding ? "Main" : "Onboarding";

  return (
    <Stack.Navigator
      screenOptions={{
        headerShown: false,
      }}
      initialRouteName={initialRoute}
    >
      <Stack.Screen name="Onboarding" component={OnboardingScreen} />
      <Stack.Screen name="Main" component={MainNavigator} />
      <Stack.Screen name="TasteProfile" component={TasteProfileScreen} />
      <Stack.Screen name="ColorPalette" component={ColorPaletteScreen} />
    </Stack.Navigator>
  );
}
