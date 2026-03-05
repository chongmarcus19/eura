import React, { useState, useEffect, createContext, useContext, useRef } from 'react';
import { createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { useNavigation } from '@react-navigation/native';
import { View, Text, ActivityIndicator } from 'react-native';
import { GestureDetector, Gesture } from 'react-native-gesture-handler';
import { runOnJS } from 'react-native-reanimated';
import { Sparkles, Grid, Calendar, ShoppingBag, User } from 'lucide-react-native';
import type { MainTabParamList, RootStackParamList } from '../types/navigation';
import { useTheme } from '../theme/ThemeContext';
import { useAuth } from '../contexts/AuthContext';
import { Sidebar } from '../components/Sidebar';
import { prefetchFeed } from '../services/api/mart.service';

// Import screens
import {
  LiveScreen,
  ClosetScreen,
  OutfitLabScreen,
  MartScreen,
  ProfileScreen,
  OnboardingScreen,
  TasteProfileScreen,
  ColorPaletteScreen,
} from '../screens';

const Tab = createBottomTabNavigator<MainTabParamList>();
const Stack = createNativeStackNavigator<RootStackParamList>();

// Create context for sidebar
interface SidebarContextType {
  sidebarVisible: boolean;
  setSidebarVisible: (visible: boolean) => void;
  activeScreen: string;
  setActiveScreen: (screen: string) => void;
  navigation: { navigate: (screen: string, params?: any) => void };
  martGap: { label: string; examples: string } | null;
  setMartGap: (gap: { label: string; examples: string } | null) => void;
}

const SidebarContext = createContext<SidebarContextType>({
  sidebarVisible: false,
  setSidebarVisible: () => {},
  activeScreen: 'Live',
  setActiveScreen: () => {},
  navigation: { navigate: () => {} },
  martGap: null,
  setMartGap: () => {},
});

export const useSidebar = () => useContext(SidebarContext);

// Wrapper to provide navigation after Tab.Navigator mounts
function TabsWrapper({ children }: { children: React.ReactNode }) {
  const navigation = useNavigation();
  const { setNavigationRef } = useContext(InternalContext);
  
  useEffect(() => {
    setNavigationRef(navigation);
  }, [navigation, setNavigationRef]);
  
  return <>{children}</>;
}

// Internal context to pass navigation ref
const InternalContext = createContext<{ navigationRef: any; setNavigationRef: (nav: any) => void }>({
  navigationRef: null,
  setNavigationRef: () => {},
});

function MainNavigator() {
  const [sidebarVisible, setSidebarVisible] = useState(false);
  const [activeScreen, setActiveScreen] = useState('Live');
  const [navigationRef, setNavigationRef] = useState<any>(null);
  const [martGap, setMartGap] = useState<{ label: string; examples: string } | null>(null);

  const handleNavigate = (view: string, params?: any) => {
    console.log('Navigating to:', view, params);
    setActiveScreen(view);
    if (navigationRef) {
      navigationRef.navigate(view, params);
    }
  };

  useEffect(() => {
    console.log('Sidebar visible state:', sidebarVisible);
  }, [sidebarVisible]);

  // Track if gesture started from edge
  const swipeStartX = useRef(0);

  // Edge swipe gesture from left to open sidebar (ChatGPT-style)
  const edgeSwipe = Gesture.Pan()
    .activeOffsetX(15)  // Start recognizing after 15px horizontal movement to the right
    .failOffsetX(-5)    // Fail if swiping left
    .failOffsetY([-20, 20])  // Fail if significant vertical movement (scrolling)
    .onBegin((event) => {
      // Capture the START position when gesture begins
      swipeStartX.current = event.x;
      if (event.x < 30) {
        console.log('[EdgeSwipe] Started from left edge at x:', Math.round(event.x));
      }
    })
    .onUpdate((event) => {
      // Only process if started from edge and swiping right
      if (swipeStartX.current < 30 && event.translationX > 15 && event.translationX < 300) {
        console.log('[EdgeSwipe] Swiping right:', Math.round(event.translationX), 'px');
      }
    })
    .onEnd((event) => {
      // Open sidebar if:
      // 1. Started from left edge (x < 30)
      // 2. Swiped right at least 80px OR had high velocity (>=500)
      const startedFromEdge = swipeStartX.current < 30;
      const sufficientDistance = event.translationX >= 80;
      const sufficientVelocity = event.velocityX >= 500;
      
      if (startedFromEdge && (sufficientDistance || sufficientVelocity)) {
        console.log('[EdgeSwipe] Opening sidebar', {
          startX: Math.round(swipeStartX.current),
          distance: Math.round(event.translationX),
          velocity: Math.round(event.velocityX)
        });
        runOnJS(setSidebarVisible)(true);
      } else {
        console.log('[EdgeSwipe] Not opening - insufficient swipe', {
          startedFromEdge,
          startX: Math.round(swipeStartX.current),
          distance: Math.round(event.translationX),
          velocity: Math.round(event.velocityX)
        });
      }
    });

  return (
    <InternalContext.Provider value={{ navigationRef, setNavigationRef }}>
      <SidebarContext.Provider
        value={{ sidebarVisible, setSidebarVisible, activeScreen, setActiveScreen, navigation: { navigate: handleNavigate }, martGap, setMartGap }}
      >
        <GestureDetector gesture={edgeSwipe}>
        <View style={{ flex: 1 }}>
        <Tab.Navigator
          screenOptions={{
            headerShown: false,
            tabBarStyle: {
              display: 'none',
            },
          }}
        >
        <Tab.Screen
          name="Live"
          options={{
            tabBarIcon: ({ color, size }) => (
              <Sparkles color={color} size={size} />
            ),
          }}
        >
          {() => (
            <TabsWrapper>
              <LiveScreen />
            </TabsWrapper>
          )}
        </Tab.Screen>
        <Tab.Screen
          name="Closet"
          options={{
            tabBarIcon: ({ color, size }) => (
              <Grid color={color} size={size} />
            ),
          }}
        >
          {() => (
            <TabsWrapper>
              <ClosetScreen />
            </TabsWrapper>
          )}
        </Tab.Screen>
        <Tab.Screen
          name="OutfitLab"
          options={{
            title: 'Outfit Lab',
            tabBarIcon: ({ color, size }) => (
              <Calendar color={color} size={size} />
            ),
          }}
        >
          {() => (
            <TabsWrapper>
              <OutfitLabScreen />
            </TabsWrapper>
          )}
        </Tab.Screen>
        <Tab.Screen
          name="Mart"
          options={{
            title: 'Eura Mart',
            tabBarIcon: ({ color, size }) => (
              <ShoppingBag color={color} size={size} />
            ),
          }}
        >
          {() => (
            <TabsWrapper>
              <MartScreen />
            </TabsWrapper>
          )}
        </Tab.Screen>
        <Tab.Screen
          name="Profile"
          options={{
            tabBarIcon: ({ color, size }) => (
              <User color={color} size={size} />
            ),
          }}
        >
          {() => (
            <TabsWrapper>
              <ProfileScreen />
            </TabsWrapper>
          )}
        </Tab.Screen>
        </Tab.Navigator>
        <Sidebar
          visible={sidebarVisible}
          onClose={() => setSidebarVisible(false)}
          activeView={activeScreen}
          onNavigate={handleNavigate}
        />
        </View>
        </GestureDetector>
      </SidebarContext.Provider>
    </InternalContext.Provider>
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
      <View style={{ flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: colors.background }}>
        <ActivityIndicator size="large" color={colors.primary} />
      </View>
    );
  }

  // Determine initial route: show onboarding if not authenticated OR if authenticated but hasn't completed onboarding
  const initialRoute = isAuthenticated && hasCompletedOnboarding ? 'Main' : 'Onboarding';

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
      <Stack.Group screenOptions={{ presentation: 'modal' }}>
        <Stack.Screen name="AddItemDialog" component={PlaceholderScreen} />
        <Stack.Screen name="FilterDialog" component={PlaceholderScreen} />
      </Stack.Group>
    </Stack.Navigator>
  );
}

// Placeholder component for modals we haven't built yet
function PlaceholderScreen() {
  const { colors } = useTheme();
  return (
    <View className="flex-1 items-center justify-center" style={{ backgroundColor: colors.background }}>
      <Text style={{ color: colors.foreground }}>Coming Soon</Text>
    </View>
  );
}
