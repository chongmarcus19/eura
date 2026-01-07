import React, { useState, useEffect, createContext, useContext, useRef } from 'react';
import { createBottomTabNavigator } from '@react-navigation/bottom-tabs';
import { createNativeStackNavigator } from '@react-navigation/native-stack';
import { useNavigation } from '@react-navigation/native';
import { View, Text } from 'react-native';
import { Sparkles, Grid, Calendar, User } from 'lucide-react-native';
import type { MainTabParamList, RootStackParamList } from '../types/navigation';
import { useTheme } from '../theme/ThemeContext';
import { Sidebar } from '../components/Sidebar';

// Import screens
import {
  LiveScreen,
  ClosetScreen,
  OutfitLabScreen,
  ProfileScreen,
  OnboardingScreen,
} from '../screens';

const Tab = createBottomTabNavigator<MainTabParamList>();
const Stack = createNativeStackNavigator<RootStackParamList>();

// Create context for sidebar
interface SidebarContextType {
  sidebarVisible: boolean;
  setSidebarVisible: (visible: boolean) => void;
  activeScreen: string;
  setActiveScreen: (screen: string) => void;
  navigation: any;
}

const SidebarContext = createContext<SidebarContextType>({
  sidebarVisible: false,
  setSidebarVisible: () => {},
  activeScreen: 'Live',
  setActiveScreen: () => {},
  navigation: null,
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

  const handleNavigate = (view: string) => {
    console.log('Navigating to:', view);
    setActiveScreen(view);
    if (navigationRef) {
      navigationRef.navigate(view);
    }
  };

  useEffect(() => {
    console.log('Sidebar visible state:', sidebarVisible);
  }, [sidebarVisible]);

  return (
    <InternalContext.Provider value={{ navigationRef, setNavigationRef }}>
      <SidebarContext.Provider
        value={{ sidebarVisible, setSidebarVisible, activeScreen, setActiveScreen, navigation: { navigate: handleNavigate } }}
      >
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
      </SidebarContext.Provider>
    </InternalContext.Provider>
  );
}

export function RootNavigator() {
  return (
    <Stack.Navigator
      screenOptions={{
        headerShown: false,
      }}
    >
      <Stack.Screen name="Onboarding" component={OnboardingScreen} />
      <Stack.Screen name="Main" component={MainNavigator} />
      <Stack.Group screenOptions={{ presentation: 'modal' }}>
        <Stack.Screen name="AddItemDialog" component={PlaceholderScreen} />
        <Stack.Screen name="FilterDialog" component={PlaceholderScreen} />
      </Stack.Group>
    </Stack.Navigator>
  );
}

// Placeholder component for modals we haven't built yet
function PlaceholderScreen() {
  return (
    <View className="flex-1 items-center justify-center bg-[#F7F6F3]">
      <Text className="text-[#0D0D0F]">Coming Soon</Text>
    </View>
  );
}
