import React, { useState, useEffect } from 'react';
import { View, Text, ScrollView, TouchableOpacity, ActivityIndicator, RefreshControl, Alert, AppState } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useFocusEffect } from '@react-navigation/native';
import { Menu, ChevronRight, Sparkles, Archive, Mic, AlertCircle, LogOut } from 'lucide-react-native';
import { Button } from '../components/ui/Button';
import { Switch } from '../components/ui/Switch';
import { useTheme } from '../theme/ThemeContext';
import { useSidebar } from '../navigation/RootNavigator';
import { useAuth } from '../contexts/AuthContext';
import { closetService } from '../services/api/closet.service';
import { outfitService } from '../services/api/outfit.service';
import * as pinterestService from '../services/api/pinterest.service';
import type { PinterestSyncStatus } from '../services/api/pinterest.service';
import { getStyleSummary, type StyleSummary } from '../services/api/user.service';

export function ProfileScreen() {
  const { toggleTheme, colorScheme, colors } = useTheme();
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const { user, isLoading: authLoading, logout, refreshUser } = useAuth();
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
  const [pinterestStatus, setPinterestStatus] = useState<PinterestSyncStatus | null>(null);
  const [pinterestLoading, setPinterestLoading] = useState(false);
  const [pollIntervalId, setPollIntervalId] = useState<NodeJS.Timeout | null>(null);

  useEffect(() => {
    setActiveScreen('Profile');
    fetchStats();
    fetchPinterestStatus();
    fetchStyleSummary();
    
    // Cleanup polling on unmount
    return () => {
      if (pollIntervalId) {
        clearInterval(pollIntervalId);
      }
    };
  }, []);

  // Start polling when sync is in progress
  useEffect(() => {
    if (pinterestStatus?.is_syncing) {
      console.log('[ProfileScreen] Starting Pinterest sync polling...');
      startPinterestPolling();
    } else if (pollIntervalId) {
      console.log('[ProfileScreen] Stopping Pinterest sync polling');
      clearInterval(pollIntervalId);
      setPollIntervalId(null);
    }
  }, [pinterestStatus?.is_syncing]);

  // Refresh status when screen comes into focus (e.g., returning from OAuth)
  useFocusEffect(
    React.useCallback(() => {
      console.log('[ProfileScreen] Screen focused, refreshing Pinterest status');
      fetchPinterestStatus();
    }, [])
  );

  const fetchStats = async () => {
    try {
      setStatsLoading(true);
      // Fetch closet items count and outfits count in parallel
      const [closetResponse, outfitsResponse] = await Promise.all([
        closetService.getItems({ limit: 1 }),
        outfitService.getOutfits({ limit: 1 }),
      ]);
      
      setStats({
        items: closetResponse.pagination.total,
        outfits: outfitsResponse.pagination.total,
      });
    } catch (error) {
      console.error('Error fetching stats:', error);
    } finally {
      setStatsLoading(false);
    }
  };

  const fetchPinterestStatus = async () => {
    try {
      const status = await pinterestService.getPinterestStatus();
      setPinterestStatus(status);
    } catch (error) {
      console.error('Error fetching Pinterest status:', error);
    }
  };

  const startPinterestPolling = () => {
    // Clear any existing interval
    if (pollIntervalId) {
      clearInterval(pollIntervalId);
    }

    // Poll every 3 seconds
    const intervalId = setInterval(async () => {
      try {
        const status = await pinterestService.getPinterestStatus();
        setPinterestStatus(status);

        // Stop polling when sync is complete
        if (!status.is_syncing && status.item_count > 0) {
          console.log('[ProfileScreen] Sync complete! Stopping polling and refreshing style summary');
          clearInterval(intervalId);
          setPollIntervalId(null);
          // Refresh style summary with new Pinterest data
          await fetchStyleSummary();
        }
      } catch (error) {
        console.error('Error polling Pinterest status:', error);
      }
    }, 3000);

    setPollIntervalId(intervalId);

    // Safety: Stop polling after 2 minutes and force refresh status
    // This handles the case where sync fails but item_count stays 0
    setTimeout(async () => {
      if (intervalId) {
        console.log('[ProfileScreen] Polling timeout reached, stopping and refreshing status');
        clearInterval(intervalId);
        setPollIntervalId(null);
        // Force refresh to get final state (success or stuck at is_syncing)
        await fetchPinterestStatus();
      }
    }, 120000);
  };

  const handleRefresh = async () => {
    setIsRefreshing(true);
    await Promise.all([refreshUser(), fetchStats(), fetchPinterestStatus(), fetchStyleSummary()]);
    setIsRefreshing(false);
  };

  const handleConnectPinterest = async () => {
    console.log('[ProfileScreen] Connect Pinterest button pressed');
    try {
      setPinterestLoading(true);
      console.log('[ProfileScreen] Starting Pinterest sync...');
      await pinterestService.startPinterestSync();
      console.log('[ProfileScreen] Pinterest sync initiated successfully');
      // OAuth flow will open in browser
      // After callback, user returns to app via deep link
      Alert.alert(
        'Pinterest Authorization',
        'You\'ll be redirected to Pinterest to authorize access. After authorization, your pins will be synced automatically.',
        [{ text: 'OK' }]
      );
    } catch (error: any) {
      console.error('[ProfileScreen] Error connecting Pinterest:', error);
      console.error('[ProfileScreen] Error details:', {
        message: error.message,
        stack: error.stack,
        name: error.name
      });
      Alert.alert('Error', error.message || 'Failed to connect Pinterest');
    } finally {
      setPinterestLoading(false);
      console.log('[ProfileScreen] Connect Pinterest flow completed');
    }
  };

  const handleDisconnectPinterest = async () => {
    Alert.alert(
      'Disconnect Pinterest',
      'Are you sure you want to remove Pinterest data from your style profile?',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Disconnect',
          style: 'destructive',
          onPress: async () => {
            try {
              setPinterestLoading(true);
              const result = await pinterestService.disconnectPinterest();
              Alert.alert('Success', result.message);
              await fetchPinterestStatus(); // Refresh status
              await fetchStyleSummary(); // Refresh style summary
            } catch (error: any) {
              console.error('Error disconnecting Pinterest:', error);
              Alert.alert('Error', error.message || 'Failed to disconnect Pinterest');
            } finally {
              setPinterestLoading(false);
            }
          },
        },
      ]
    );
  };

  const handleLogout = async () => {
    await logout();
    // Navigation to login screen would happen automatically via AuthContext
  };

  const darkMode = colorScheme === 'dark';

  const handleDarkModeToggle = (value: boolean) => {
    toggleTheme();
  };

  // Get user initials for avatar
  const getInitials = () => {
    if (!user?.name) return 'U';
    const parts = user.name.split(' ');
    if (parts.length >= 2) {
      return (parts[0][0] + parts[1][0]).toUpperCase();
    }
    return parts[0][0].toUpperCase();
  };

  // Fetch comprehensive style summary
  const fetchStyleSummary = async () => {
    try {
      console.log('[ProfileScreen] 🔍 Fetching style summary...');
      setSummaryLoading(true);
      const summary = await getStyleSummary();
      console.log('[ProfileScreen] ✅ Style summary received:', JSON.stringify(summary, null, 2));
      console.log('[ProfileScreen] pinterestPins:', summary.pinterestPins);
      console.log('[ProfileScreen] summary text:', summary.summary);
      setStyleSummary(summary);
    } catch (error) {
      console.error('[ProfileScreen] ❌ Error fetching style summary:', error);
      // Keep null state, UI will show loading/fallback
    } finally {
      setSummaryLoading(false);
    }
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView className="flex-1">
        {/* Header */}
        <View style={{ borderBottomWidth: 1, borderBottomColor: colors.border }} className="px-4 py-3">
          <View className="flex-row items-center justify-between">
            <TouchableOpacity 
              onPress={() => setSidebarVisible(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
            >
              <Menu color={colors.foreground} size={24} />
            </TouchableOpacity>
            <Text style={{ color: colors.foreground }} className="text-xl font-semibold">Profile</Text>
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
                <Text style={{ color: colors.primaryForeground }} className="text-2xl font-semibold">
                  {getInitials()}
                </Text>
              </View>
            </View>
          </View>

          <View className="mt-16 px-6">
            <Text style={{ color: colors.foreground }} className="text-center text-xl font-semibold mb-1">
              {user?.name || 'Guest User'}
            </Text>
            <Text style={{ color: colors.mutedForeground }} className="text-center mb-6">
              {user?.email || 'Fashion Enthusiast'}
            </Text>

            {/* Stats */}
            <View className="flex-row gap-4 mb-8">
              <View
                style={{
                  backgroundColor: `${colors.primary}20`,
                  borderWidth: 1,
                  borderColor: `${colors.primary}40`,
                }}
                className="flex-1 text-center p-5 rounded-2xl"
              >
                {statsLoading ? (
                  <ActivityIndicator size="small" color={colors.primary} />
                ) : (
                  <Text style={{ color: colors.foreground }} className="text-2xl font-semibold mb-1 text-center">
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
                  backgroundColor: `${colors.primary}20`,
                  borderWidth: 1,
                  borderColor: `${colors.primary}40`,
                }}
                className="flex-1 text-center p-5 rounded-2xl"
              >
                {statsLoading ? (
                  <ActivityIndicator size="small" color={colors.primary} />
                ) : (
                  <Text style={{ color: colors.foreground }} className="text-2xl font-semibold mb-1 text-center">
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
                backgroundColor: `${colors.primary}20`,
                borderWidth: 1,
                borderColor: `${colors.primary}40`,
              }}
              className="mb-8 p-5 rounded-2xl"
            >
              <View className="flex-row items-center justify-between mb-2">
                <Text style={{ color: colors.foreground }} className="font-semibold">Style Summary</Text>
                {styleSummary && styleSummary.pinterestPins > 0 && (
                  <Text style={{ color: colors.primary }} className="text-sm font-medium">
                    {styleSummary.pinterestPins} pins analyzed
                  </Text>
                )}
              </View>
              {summaryLoading ? (
                <View className="flex-row items-center gap-2">
                  <ActivityIndicator size="small" color={colors.primary} />
                  <Text style={{ color: colors.mutedForeground }}>Loading your style profile...</Text>
                </View>
              ) : (
                <Text style={{ color: colors.mutedForeground }}>
                  {styleSummary?.summary || "Start building your style profile by connecting Pinterest, adding items to your closet, or saving outfits!"}
                </Text>
              )}
            </View>

            {/* App Settings */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">App Settings</Text>
              <View className="gap-2">
                <View
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Dark Mode</Text>
                  <Switch value={darkMode} onValueChange={handleDarkModeToggle} />
                </View>
                <View
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Notifications</Text>
                  <Switch value={notifications} onValueChange={setNotifications} />
                </View>
              </View>
            </View>

            {/* AI Features */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">AI Features</Text>
              <View className="gap-2">
                <View
                  style={{
                    backgroundColor: `${colors.primary}20`,
                    borderWidth: 1,
                    borderColor: `${colors.primary}40`,
                  }}
                  className="p-4 rounded-xl"
                >
                  <View className="flex-row items-center justify-between">
                    <View className="flex-row items-center gap-3 flex-1">
                      <Mic size={20} color={colors.primary} />
                      <View className="flex-1">
                        <Text style={{ color: colors.foreground }} className="font-medium">Voice Activation</Text>
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">Say "Hey Mira" to activate</Text>
                      </View>
                    </View>
                    <Switch value={voiceActivation} onValueChange={setVoiceActivation} />
                  </View>
                </View>
                <TouchableOpacity
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Manage Preferences</Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
              </View>
            </View>

            {/* Pinterest Integration */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">Pinterest Style Sync</Text>
              <View
                style={{
                  backgroundColor: pinterestStatus?.has_pinterest_data ? `${colors.primary}20` : colors.secondary,
                  borderWidth: 1,
                  borderColor: pinterestStatus?.has_pinterest_data ? `${colors.primary}40` : colors.border,
                }}
                className="p-4 rounded-xl"
              >
                {pinterestStatus?.has_pinterest_data ? (
                  <View>
                    <View className="flex-row items-center justify-between mb-3">
                      <View className="flex-1">
                        <Text style={{ color: colors.foreground }} className="font-medium mb-1">
                          Pinterest Connected ✓
                        </Text>
                        {pinterestStatus.is_syncing ? (
                          <View className="flex-row items-center">
                            <ActivityIndicator size="small" color={colors.primary} style={{ marginRight: 8 }} />
                            <Text style={{ color: colors.mutedForeground }} className="text-sm">
                              Analyzing your style...
                            </Text>
                          </View>
                        ) : (
                          <>
                            <Text style={{ color: colors.mutedForeground }} className="text-sm">
                              {pinterestStatus.item_count} pins analyzed • {Math.round(pinterestStatus.confidence * 100)}% confidence
                            </Text>
                            {pinterestStatus.last_synced_at && (
                              <Text style={{ color: colors.mutedForeground }} className="text-xs mt-1">
                                Last synced: {new Date(pinterestStatus.last_synced_at).toLocaleDateString()} at {new Date(pinterestStatus.last_synced_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
                              </Text>
                            )}
                          </>
                        )}
                      </View>
                      <Sparkles size={24} color={colors.primary} />
                    </View>
                    
                    {/* Show buttons when NOT syncing OR when polling stopped (timeout/error) */}
                    {(!pinterestStatus.is_syncing || (pinterestStatus.is_syncing && !pollIntervalId)) && (
                      <View className="flex-row gap-2">
                        <TouchableOpacity
                          onPress={handleConnectPinterest}
                          disabled={pinterestLoading}
                          style={{ 
                            backgroundColor: colors.primary,
                            opacity: pinterestLoading ? 0.5 : 1,
                          }}
                          className="flex-1 rounded-lg py-2 items-center"
                        >
                          {pinterestLoading ? (
                            <ActivityIndicator size="small" color={colors.primaryForeground} />
                          ) : (
                            <Text style={{ color: colors.primaryForeground }} className="font-medium text-sm">
                              Re-sync
                            </Text>
                          )}
                        </TouchableOpacity>
                        <TouchableOpacity
                          onPress={handleDisconnectPinterest}
                          disabled={pinterestLoading}
                          style={{ 
                            backgroundColor: colors.secondary,
                            borderWidth: 1,
                            borderColor: colors.destructive,
                          }}
                          className="flex-1 rounded-lg py-2 items-center"
                        >
                          <Text style={{ color: colors.destructive }} className="font-medium text-sm">
                            Disconnect
                          </Text>
                        </TouchableOpacity>
                      </View>
                    )}
                    
                    {/* Show message during sync */}
                    {pinterestStatus.is_syncing && pollIntervalId && (
                      <Text style={{ color: colors.mutedForeground }} className="text-xs text-center mt-2">
                        This may take up to 30 seconds
                      </Text>
                    )}
                    
                    {/* Show error message if stuck syncing */}
                    {pinterestStatus.is_syncing && !pollIntervalId && (
                      <Text style={{ color: colors.destructive }} className="text-xs text-center mt-2">
                        Sync may have encountered an issue. Try re-syncing.
                      </Text>
                    )}
                  </View>
                ) : (
                  <View>
                    <View className="flex-row items-center mb-3">
                      <View className="flex-1">
                        <Text style={{ color: colors.foreground }} className="font-medium mb-1">
                          Connect Pinterest
                        </Text>
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">
                          Sync your pins to enhance Mira's understanding of your style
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
            </View>

            {/* Privacy */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">Privacy</Text>
              <View className="gap-2">
                <TouchableOpacity
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Manage Data</Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
                <TouchableOpacity
                  style={{ backgroundColor: colors.secondary }}
                  className="flex-row items-center justify-between p-4 rounded-xl"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">Camera & Microphone</Text>
                  <ChevronRight size={20} color={colors.foreground} />
                </TouchableOpacity>
              </View>
            </View>

            {/* Edit Profile Button */}
            <TouchableOpacity
              style={{ backgroundColor: colors.primary }}
              className="w-full rounded-full h-12 mb-4 items-center justify-center"
            >
              <Text style={{ color: colors.primaryForeground }} className="font-semibold">Edit Profile</Text>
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
              >
                <LogOut size={18} color={colors.destructive} />
                <Text style={{ color: colors.destructive }} className="font-semibold">Log Out</Text>
              </TouchableOpacity>
            )}
          </View>
        </ScrollView>
      </SafeAreaView>
    </View>
  );
}
