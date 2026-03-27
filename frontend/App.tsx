import './global.css';
import React, { useEffect } from 'react';
import { StatusBar } from 'expo-status-bar';
import { NavigationContainer } from '@react-navigation/native';
import { GestureHandlerRootView } from 'react-native-gesture-handler';
import { Linking, Alert } from 'react-native';
import * as Sentry from '@sentry/react-native';
import { ThemeProvider, useTheme } from './src/theme/ThemeContext';
import { AuthProvider } from './src/contexts/AuthContext';
import { ErrorBoundary } from './src/components/ErrorBoundary';
import { RootNavigator } from './src/navigation/RootNavigator';
import * as pinterestService from './src/services/api/pinterest.service';
import { GoogleSignin } from '@react-native-google-signin/google-signin';

const SENTRY_DSN = process.env.EXPO_PUBLIC_SENTRY_DSN;
if (SENTRY_DSN) {
  Sentry.init({
    dsn: SENTRY_DSN,
    environment: __DEV__ ? 'development' : 'production',
    tracesSampleRate: 0.5,
    enabled: !__DEV__,
  });
}

// Note: LiveKit WebRTC polyfills are handled in the useLiveKit hook
// to ensure compatibility with Expo Go

function AppContent() {
  const { colorScheme } = useTheme();

  // Handle deep linking for Pinterest OAuth callback
  useEffect(() => {
    const handleDeepLink = async (event: { url: string }) => {
      const { url } = event;
      console.log('Deep link received:', url);
      
      // Handle Pinterest callback
      if (url.includes('pinterest-success') || url.includes('pinterest-error')) {
        const result = pinterestService.handlePinterestCallback(url);
        
        if (result.success) {
          console.log('[App] Pinterest OAuth successful');
          // No Alert — TasteProfileScreen and PinterestStep handle the callback UX
        } else {
          Alert.alert('Pinterest Error', result.message);
        }
      }
    };

    // Listen for incoming deep links
    const subscription = Linking.addEventListener('url', handleDeepLink);

    // Check if app was opened with a deep link
    Linking.getInitialURL().then((url) => {
      if (url) {
        handleDeepLink({ url });
      }
    });

    return () => {
      subscription.remove();
    };
  }, []);

  return (
    <GestureHandlerRootView style={{ flex: 1 }}>
      <NavigationContainer>
        <StatusBar style={colorScheme === 'dark' ? 'light' : 'dark'} />
        <RootNavigator />
      </NavigationContainer>
    </GestureHandlerRootView>
  );
}

export default function App() {
  useEffect(() => {
    const iosClientId = process.env.EXPO_PUBLIC_GOOGLE_IOS_CLIENT_ID;
    console.log('[Auth] Configuring Google Sign-In, iosClientId:', iosClientId ? `${iosClientId.substring(0, 20)}...` : 'MISSING');
    GoogleSignin.configure({
      iosClientId,
    });
  }, []);

  return (
    <ErrorBoundary>
      <ThemeProvider>
        <AuthProvider>
          <AppContent />
        </AuthProvider>
      </ThemeProvider>
    </ErrorBoundary>
  );
}
