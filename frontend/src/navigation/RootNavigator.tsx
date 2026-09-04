import React, { useEffect, useMemo, useState } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { SidebarContext, useSidebar } from "../contexts/SidebarContext";
import {
  createMaterialTopTabNavigator,
  type MaterialTopTabBarProps,
} from "@react-navigation/material-top-tabs";
import { createNativeStackNavigator } from "@react-navigation/native-stack";
import { View, TouchableOpacity } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import Svg, { Path } from "react-native-svg";
import Animated, {
  Easing,
  useAnimatedStyle,
  useSharedValue,
  withSequence,
  withTiming,
} from "react-native-reanimated";
import type { MainTabParamList, RootStackParamList } from "../types/navigation";
import { useTheme } from "../theme/ThemeContext";
import { useAuth } from "../contexts/AuthContext";
import { prefetchFeed } from "../services/api/mart.service";
import { MAIN_TAB_BAR_HEIGHT } from "./layout";
import { ONBOARDING_KEYS } from "../services/api/config";
import { resolveRootAuthRoute } from "./rootAuthRoute";
import { HangerLoader } from "../components/ui/HangerLoader";
import { selectionHaptic } from "../utils/haptics";

// Import screens
import { LiveScreen, MartScreen, ProfileScreen, OnboardingScreen } from "../screens";

const Tab = createMaterialTopTabNavigator<MainTabParamList>();
const Stack = createNativeStackNavigator<RootStackParamList>();

type HandDrawnIconProps = {
  color: string;
  size: number;
  strokeWidth: number;
};

function HandDrawnProfileIcon({ color, size, strokeWidth }: HandDrawnIconProps) {
  return (
    <Svg width={size} height={size} viewBox="0 0 32 32" fill="none">
      <Path
        d="M12.5 10.1c-.2-3.4 1.5-5.6 4.3-5.7 3-.1 4.7 2.2 4.1 5.5-.4 3-2.4 4.8-4.5 4.8-2.2 0-3.7-1.6-3.9-4.6Z"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <Path
        d="M6.1 27.4c.3-5.1 3.1-8.2 7.3-8.8 4.8-1 9.5 1.1 11.6 4.6.7 1.3 1.2 2.8 1.2 4.5"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

function HandDrawnEuraIcon({ color, size, strokeWidth }: HandDrawnIconProps) {
  return (
    <Svg width={size} height={size} viewBox="0 0 32 32" fill="none">
      <Path
        d="M16.2 4.3c6.6-.1 11.4 4.8 11.5 11.4.2 6.8-4.5 11.8-11.2 11.9C9.7 27.8 4.4 23 4.4 16.2 4.3 9.7 9.4 4.5 16.2 4.3Z"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <Path
        d="M10.3 11.8c1.2-1.7 3-2.7 5-3.1"
        stroke={color}
        strokeWidth={Math.max(2, strokeWidth - 0.5)}
        strokeLinecap="round"
      />
    </Svg>
  );
}

function HandDrawnMartIcon({ color, size, strokeWidth }: HandDrawnIconProps) {
  return (
    <Svg width={size} height={size} viewBox="0 0 32 32" fill="none">
      <Path
        d="M6.9 10.4c4.4-.8 12.2-.4 17.8.2l-1.1 15.6c-3.8.9-11.2.9-16 .1Z"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <Path
        d="M11.1 10.6c.2-3.9 2.2-5.7 4.8-5.5 2.8.1 4.4 2.2 4.2 5.7"
        stroke={color}
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Svg>
  );
}

type IconTabButtonProps = {
  routeName: keyof MainTabParamList;
  focused: boolean;
  color: string;
  label: string;
  onPress: () => void;
  onLongPress: () => void;
};

function IconTabButton({
  routeName,
  focused,
  color,
  label,
  onPress,
  onLongPress,
}: IconTabButtonProps) {
  const pressScale = useSharedValue(1);
  const verticalNudge = useSharedValue(0);
  const rotation = useSharedValue(0);

  const iconStyle = useAnimatedStyle(() => ({
    transform: [
      { translateY: verticalNudge.value },
      { scale: pressScale.value },
      { rotate: `${rotation.value}deg` },
    ],
  }));
  const handlePress = () => {
    pressScale.value = withSequence(
      withTiming(0.965, { duration: 45, easing: Easing.out(Easing.cubic) }),
      withTiming(1.035, { duration: 80, easing: Easing.out(Easing.cubic) }),
      withTiming(1, { duration: 70, easing: Easing.inOut(Easing.cubic) }),
    );

    if (routeName === "Mart") {
      verticalNudge.value = withSequence(
        withTiming(-1.5, { duration: 70, easing: Easing.out(Easing.cubic) }),
        withTiming(0, { duration: 100, easing: Easing.inOut(Easing.cubic) }),
      );
    } else if (routeName === "Live") {
      rotation.value = withSequence(
        withTiming(-1.25, { duration: 55, easing: Easing.out(Easing.cubic) }),
        withTiming(0.75, { duration: 75, easing: Easing.inOut(Easing.cubic) }),
        withTiming(0, { duration: 75, easing: Easing.inOut(Easing.cubic) }),
      );
    } else {
      verticalNudge.value = withSequence(
        withTiming(-0.75, { duration: 65, easing: Easing.out(Easing.cubic) }),
        withTiming(0, { duration: 90, easing: Easing.inOut(Easing.cubic) }),
      );
    }

    onPress();
  };

  const Icon =
    routeName === "Live"
      ? HandDrawnEuraIcon
      : routeName === "Mart"
        ? HandDrawnMartIcon
        : HandDrawnProfileIcon;

  return (
    <TouchableOpacity
      onPress={handlePress}
      onLongPress={onLongPress}
      activeOpacity={1}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ selected: focused }}
      style={{ flex: 1, alignItems: "center", justifyContent: "center", height: 44 }}
    >
      <Animated.View style={iconStyle}>
        <Icon color={color} size={29} strokeWidth={focused ? 3 : 2.65} />
      </Animated.View>
    </TouchableOpacity>
  );
}

function IconTabBar({ state, descriptors, navigation }: MaterialTopTabBarProps) {
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const { beatsActive, liveOverlayActive } = useSidebar();

  // The authored onboarding beats own the whole screen. Their overlay renders
  // full-bleed, so hiding the tab bar removes navigation targets outside it.
  if (beatsActive || liveOverlayActive) return null;

  return (
    <View
      style={{
        flexDirection: "row",
        alignItems: "center",
        justifyContent: "space-around",
        height: MAIN_TAB_BAR_HEIGHT + insets.bottom,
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
        const color = focused ? colors.primary : colors.mutedForeground;

        const onPress = () => {
          const event = navigation.emit({
            type: "tabPress",
            target: route.key,
            canPreventDefault: true,
          });
          if (!focused && !event.defaultPrevented) {
            selectionHaptic();
            navigation.navigate(route.name);
          }
        };

        return (
          <IconTabButton
            key={route.key}
            routeName={route.name as keyof MainTabParamList}
            focused={focused}
            color={color}
            label={options.tabBarAccessibilityLabel ?? options.title ?? route.name}
            onPress={onPress}
            onLongPress={() => navigation.emit({ type: "tabLongPress", target: route.key })}
          />
        );
      })}
    </View>
  );
}

// Stable identities for the retired sidebar surface. Declared once at module scope
// so they cannot re-trigger the context memo below.
const NOOP = () => {};
const NOOP_NAVIGATION = { navigate: () => {} };

function MainNavigator() {
  const [activeScreen, setActiveScreen] = useState("Live");
  const [martGap, setMartGap] = useState<{ label: string; examples: string } | null>(null);
  const [beatsActive, setBeatsActive] = useState(false);
  const [liveOverlayActive, setLiveOverlayActive] = useState(false);
  const [horizontalArtifactActive, setHorizontalArtifactActive] = useState(false);

  // Memoised because this value reaches every screen at once.
  //
  // As an inline literal it was a new object on every MainNavigator render, and
  // MainNavigator re-renders on every tab focus (the `listeners` below call
  // setActiveScreen). So each swipe re-rendered LiveScreen, MartScreen,
  // ProfileScreen AND the tab bar — all while the pager was still settling. The
  // gesture is native and was never the problem; the JS work landing on top of it was.
  const sidebarValue = useMemo(
    () => ({
      // Retained temporarily for Mart's contextual shopping handoff. Navigation now lives in
      // the visible tab bar rather than the sidebar.
      sidebarVisible: false,
      setSidebarVisible: NOOP,
      activeScreen,
      setActiveScreen,
      navigation: NOOP_NAVIGATION,
      martGap,
      setMartGap,
      beatsActive,
      setBeatsActive,
      liveOverlayActive,
      setLiveOverlayActive,
      horizontalArtifactActive,
      setHorizontalArtifactActive,
    }),
    [activeScreen, martGap, beatsActive, liveOverlayActive, horizontalArtifactActive],
  );

  return (
    <SidebarContext.Provider value={sidebarValue}>
      <View style={{ flex: 1 }}>
        <Tab.Navigator
          initialRouteName="Live"
          tabBarPosition="bottom"
          tabBar={(props) => <IconTabBar {...props} />}
          screenOptions={({ route }) => ({
            headerShown: false,
            tabBarAccessibilityLabel: route.name === "Live" ? "Eura" : route.name,
            // Onboarding owns the whole screen, so it must own the gesture too.
            //
            // Beats 2-5 render as a full-bleed overlay ON LiveScreen, which is a
            // Tab.Screen of this pager — hiding the tab bar (see IconTabBar above)
            // removed the buttons but left the swipe, so a user could slide out of
            // their first conversation with Eura into the Mart feed mid-sentence.
            //
            // beatsActive is mirrored from LiveScreen's areBeatsActive. The
            // first conversation now happens on the normal Eura page.
            // A horizontal artifact carousel sits inside this pager. At either
            // end, iOS can hand its overscroll drag to the parent pager and pull
            // Mart/Profile onscreen. Keep navigation available through the tab
            // bar, but let the artifact exclusively own horizontal gestures
            // while it is visible on Live.
            swipeEnabled:
              !beatsActive &&
              !liveOverlayActive &&
              !(activeScreen === "Live" && horizontalArtifactActive),
            // Match a tab press to the pager's native horizontal swipe transition.
            animationEnabled: true,
            lazy: true,
          })}
        >
          <Tab.Screen
            name="Mart"
            options={{ title: "Eura Mart" }}
            listeners={{ focus: () => setActiveScreen("Mart") }}
            component={MartScreen}
          />
          <Tab.Screen
            name="Live"
            options={{ title: "Eura" }}
            listeners={{ focus: () => setActiveScreen("Live") }}
            component={LiveScreen}
          />
          <Tab.Screen
            name="Profile"
            listeners={{ focus: () => setActiveScreen("Profile") }}
            component={ProfileScreen}
          />
        </Tab.Navigator>
      </View>
    </SidebarContext.Provider>
  );
}

export function RootNavigator() {
  const { isAuthenticated, isBootstrapping, hasCompletedOnboarding } = useAuth();
  const { colors } = useTheme();

  // Prefetch mart feed images in the background once authenticated — but NOT while the
  // onboarding beats are still pending.
  //
  // hasCompletedOnboarding flips at `OnboardingScreen.enterBeats()`, BEFORE Beats 2-5 run, and
  // the gender pick is collected in Beat 3. Prefetching off that flag alone fired GET /mart/feed
  // while `gender_preference` was still NULL, which kicked off the ~50s background drop build on
  // the men-first default. The drop is a STABLE DROP — built once and served verbatim forever —
  // so a womenswear user's feed was menswear permanently (observed on four accounts).
  //
  // BEATS_PENDING is set by enterBeats and cleared when the beats finish, so waiting on it means
  // the first build cannot start before the gender it needs exists. A returning user has no
  // pending flag and prefetches exactly as before. The backend keeps its own belt: a stored drop
  // built for the wrong gender is discarded and rebuilt at serve time.
  useEffect(() => {
    if (!(isAuthenticated && hasCompletedOnboarding)) return;
    let cancelled = false;
    void (async () => {
      try {
        const beatsPending = await AsyncStorage.getItem(ONBOARDING_KEYS.BEATS_PENDING);
        if (beatsPending === "true") return;
      } catch {
        // Storage unreadable: prefetching is an optimization, so fall through rather
        // than stranding a returning user without a warm feed.
      }
      if (!cancelled) prefetchFeed();
    })();
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, hasCompletedOnboarding]);

  // Show the loading screen ONLY while the mount-time token check is resolving.
  //
  // This used to read the shared `isLoading`, which every auth call also sets. That
  // swapped the whole Stack.Navigator for this loader mid-register, unmounting
  // OnboardingScreen and destroying authMode/email/password/name. On any signup
  // failure the navigator remounted at initialRouteName, authMode re-initialised to
  // "welcome", and the user was dropped on the welcome screen with a blank form —
  // then the Alert fired on top of it. The screen's own inline spinner was dead code
  // because this unmount always won.
  if (isBootstrapping) {
    return (
      <View
        style={{
          flex: 1,
          justifyContent: "center",
          alignItems: "center",
          backgroundColor: colors.background,
        }}
      >
        <HangerLoader size={48} color={colors.primary} />
      </View>
    );
  }

  const rootRoute = resolveRootAuthRoute(isAuthenticated, hasCompletedOnboarding);

  // Register exactly one side of the auth boundary. `initialRouteName` plus a
  // navigator key was not strong enough here: native navigator state could remain
  // parked on Main after `user` became null, leaving Profile rendered as "Guest
  // User". With Main absent from the signed-out tree, that state is impossible.
  return (
    <Stack.Navigator
      key={rootRoute}
      screenOptions={{
        headerShown: false,
        // iOS rounds the top corners of some keyboards. The native stack scene is what shows
        // through those transparent corners, so keep it on the active Eura surface rather than
        // React Navigation's default white. This is independent of keyboard or phone dimensions.
        contentStyle: { backgroundColor: colors.background },
      }}
    >
      {rootRoute === "Onboarding" ? (
        <Stack.Screen name="Onboarding" component={OnboardingScreen} />
      ) : (
        <Stack.Screen name="Main" component={MainNavigator} />
      )}
    </Stack.Navigator>
  );
}
