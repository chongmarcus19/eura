import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  View,
  Text,
  ScrollView,
  TouchableOpacity,
  ActivityIndicator,
  Alert,
  RefreshControl,
  Linking,
  Modal,
} from 'react-native';
import { Image } from 'expo-image';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useNavigation, useRoute, type RouteProp } from '@react-navigation/native';
import { ArrowLeft, RefreshCw, Unplug, Info, X } from 'lucide-react-native';
import type { RootStackParamList } from '../types/navigation';
import { useTheme } from '../theme/ThemeContext';
import { withAlpha } from '../utils/withAlpha';
import { FeatureFlags } from '../config/featureFlags';
import * as pinterestService from '../services/api/pinterest.service';
import type {
  PinterestStatus,
  TasteProfile,
  StyleSignal,
  Board,
} from '../services/api/pinterest.service';

export function TasteProfileScreen() {
  const { colors } = useTheme();
  const navigation = useNavigation();
  const route = useRoute<RouteProp<RootStackParamList, 'TasteProfile'>>();
  const autoConnect = route.params?.autoConnect;

  const [profile, setProfile] = useState<TasteProfile | null>(null);
  const [signals, setSignals] = useState<StyleSignal[]>([]);
  const [signalCount, setSignalCount] = useState(0);
  const [pinterestStatus, setPinterestStatus] = useState<PinterestStatus | null>(null);

  const [profileLoading, setProfileLoading] = useState(true);
  const [signalsLoading, setSignalsLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [creatingBoard, setCreatingBoard] = useState(false);

  // Board picker modal state
  const [showBoardPicker, setShowBoardPicker] = useState(false);
  const [availableBoards, setAvailableBoards] = useState<Board[]>([]);
  const [pickerSelectedIds, setPickerSelectedIds] = useState<Set<string>>(new Set());
  const [loadingBoards, setLoadingBoards] = useState(false);

  const pollRef = useRef<NodeJS.Timeout | null>(null);
  const boardCreationAttempted = useRef(false);
  const linkingSubRef = useRef<ReturnType<typeof Linking.addEventListener> | null>(null);

  // ── Data fetching ─────────────────────────────────────────────────

  const fetchAll = useCallback(async () => {
    await Promise.all([fetchProfile(), fetchSignals(), fetchStatus()]);
  }, []);

  const fetchProfile = async () => {
    try {
      setProfileLoading(true);
      const data = await pinterestService.getTasteProfile();
      setProfile(data);
    } catch {
      // Profile may not exist yet
    } finally {
      setProfileLoading(false);
    }
  };

  const fetchSignals = async () => {
    try {
      setSignalsLoading(true);
      const data = await pinterestService.getStyleSignals();
      setSignals(data.signals);
      setSignalCount(data.count);
    } catch {
      // Signals may not exist yet
    } finally {
      setSignalsLoading(false);
    }
  };

  const fetchStatus = async () => {
    try {
      const status = await pinterestService.getPinterestStatus();
      setPinterestStatus(status);
      return status;
    } catch {
      return null;
    }
  };

  useEffect(() => {
    fetchAll();
    return () => {
      stopPolling();
      linkingSubRef.current?.remove();
    };
  }, []);

  // Auto-start polling when navigating here mid-scan (e.g. from onboarding)
  useEffect(() => {
    if (pinterestStatus?.onboarding_status === 'scanning' && !pollRef.current) {
      startPolling();
    }
  }, [pinterestStatus?.onboarding_status]);

  // Auto-trigger connect flow when navigated here with autoConnect param
  const autoConnectTriggered = useRef(false);
  useEffect(() => {
    if (autoConnect && !autoConnectTriggered.current && pinterestStatus !== null && !pinterestStatus.has_pinterest_data) {
      autoConnectTriggered.current = true;
      handleReconnect();
    }
  }, [autoConnect, pinterestStatus]);

  // Auto-create Mira board if connected but no board exists
  useEffect(() => {
    if (
      FeatureFlags.ENABLE_STYLE_BOARD &&
      pinterestStatus &&
      pinterestStatus.has_pinterest_data &&
      pinterestStatus.onboarding_completed &&
      !pinterestStatus.mira_board_id &&
      !boardCreationAttempted.current &&
      !creatingBoard
    ) {
      boardCreationAttempted.current = true;
      handleCreateBoard();
    }
  }, [pinterestStatus]);

  // ── Polling ───────────────────────────────────────────────────────

  const startPolling = () => {
    stopPolling();
    pollRef.current = setInterval(async () => {
      const status = await fetchStatus();
      if (status && status.onboarding_status !== 'scanning') {
        stopPolling();
        setSyncing(false);
        // Refresh data after sync completes
        await Promise.all([fetchProfile(), fetchSignals()]);
      }
    }, 3000);

    // Safety timeout: 2 minutes
    setTimeout(() => {
      if (pollRef.current) {
        stopPolling();
        setSyncing(false);
        fetchStatus();
      }
    }, 120000);
  };

  const stopPolling = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  // ── Actions ───────────────────────────────────────────────────────

  const handleCreateBoard = async () => {
    try {
      setCreatingBoard(true);
      await pinterestService.createMiraBoard();
      // Poll for board creation completion or failure
      let attempts = 0;
      const checkBoard = setInterval(async () => {
        attempts++;
        const status = await fetchStatus();
        if (status?.mira_board_id) {
          clearInterval(checkBoard);
          setCreatingBoard(false);
        } else if (status?.failure_reason || attempts > 20) {
          clearInterval(checkBoard);
          setCreatingBoard(false);
          if (status?.failure_reason === 'insufficient_scopes') {
            Alert.alert('Permission Needed', 'Eura needs write access to create boards. Try disconnecting and reconnecting Pinterest.');
          } else if (status?.failure_reason) {
            Alert.alert('Error', 'Failed to create the style board. Please try again later.');
          }
        }
      }, 3000);
    } catch (error: any) {
      setCreatingBoard(false);
      Alert.alert('Error', error?.message || 'Failed to start board creation');
    }
  };

  const handleSyncNow = async () => {
    try {
      setSyncing(true);
      await pinterestService.triggerSync();
      startPolling();
    } catch (error: any) {
      setSyncing(false);
      if (error?.response?.status === 409) {
        Alert.alert('Sync In Progress', 'A sync is already running. Please wait.');
        startPolling();
      } else {
        Alert.alert('Error', error?.message || 'Failed to start sync');
      }
    }
  };

  const handleDeleteSignal = (signal: StyleSignal) => {
    Alert.alert(
      'Remove Reference',
      'Remove this style reference? This will affect your taste profile.',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Remove',
          style: 'destructive',
          onPress: async () => {
            try {
              await pinterestService.deleteStyleSignal(signal.signal_id);
              await Promise.all([fetchSignals(), fetchProfile()]);
            } catch (error: any) {
              Alert.alert('Error', error?.message || 'Failed to remove signal');
            }
          },
        },
      ],
    );
  };

  const handleDisconnect = () => {
    Alert.alert(
      'Disconnect Pinterest',
      'This will remove all Pinterest style references. Upload references will be preserved.',
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Disconnect',
          style: 'destructive',
          onPress: async () => {
            try {
              await pinterestService.disconnectPinterest();
              navigation.goBack();
            } catch (error: any) {
              Alert.alert('Error', error?.message || 'Failed to disconnect');
            }
          },
        },
      ],
    );
  };

  const handleReconnect = async () => {
    try {
      // Clean up any existing listener
      linkingSubRef.current?.remove();

      // Listen for OAuth callback deep link BEFORE opening browser
      linkingSubRef.current = Linking.addEventListener('url', async (event) => {
        if (!event.url.includes('pinterest')) return;
        linkingSubRef.current?.remove();
        linkingSubRef.current = null;

        if (event.url.includes('pinterest-error')) {
          setSyncing(false);
          return;
        }

        // pinterest-success: fetch boards and show picker
        setSyncing(false);
        setLoadingBoards(true);
        setShowBoardPicker(true);
        try {
          const boards = await pinterestService.getBoards();
          setAvailableBoards(boards);
          // Pre-select fashion boards
          const preSelected = new Set<string>();
          for (const b of boards) {
            if (b.fashion_confidence > 0.5 && preSelected.size < 5) {
              preSelected.add(b.id);
            }
          }
          setPickerSelectedIds(preSelected);
        } catch {
          setShowBoardPicker(false);
          Alert.alert('Error', 'Failed to load Pinterest boards.');
        } finally {
          setLoadingBoards(false);
        }
      });

      await pinterestService.startPinterestAuth();
      setSyncing(true);
    } catch (error: any) {
      setSyncing(false);
      Alert.alert('Error', error?.message || 'Failed to open Pinterest authorization');
    }
  };

  const togglePickerBoard = (boardId: string) => {
    setPickerSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(boardId)) {
        next.delete(boardId);
      } else if (next.size < 5) {
        next.add(boardId);
      }
      return next;
    });
  };

  const handlePickerAnalyze = async () => {
    if (pickerSelectedIds.size === 0) return;
    setShowBoardPicker(false);
    setSyncing(true);
    try {
      await pinterestService.startOnboarding(Array.from(pickerSelectedIds));
      await fetchStatus();
      startPolling();
    } catch {
      setSyncing(false);
      Alert.alert('Error', 'Failed to start Pinterest analysis.');
    }
  };

  const handleRefresh = async () => {
    setRefreshing(true);
    await fetchAll();
    setRefreshing(false);
  };

  // ── Derived state ─────────────────────────────────────────────────

  const isSyncing = syncing || pinterestStatus?.onboarding_status === 'scanning';
  const failureReason = pinterestStatus?.failure_reason;
  const lastSynced = pinterestStatus?.last_synced_at;
  const isConnected = pinterestStatus?.has_pinterest_data ?? false;
  const hasMiraBoard = !!pinterestStatus?.mira_board_id;

  // ── Render ────────────────────────────────────────────────────────

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView style={{ flex: 1 }}>
        {/* Header */}
        <View
          style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
          className="px-4 py-3 flex-row items-center"
        >
          <TouchableOpacity
            onPress={() => navigation.goBack()}
            className="w-10 h-10 items-center justify-center"
          >
            <ArrowLeft color={colors.foreground} size={24} />
          </TouchableOpacity>
          <Text
            style={{ color: colors.foreground }}
            className="flex-1 text-lg font-semibold text-center"
          >
            My Taste Profile
          </Text>
          <View className="w-10" />
        </View>

        <ScrollView
          className="flex-1"
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={handleRefresh}
              tintColor={colors.primary}
            />
          }
        >
          <View className="px-5 pt-5 pb-8">
            {/* ── Summary ────────────────────────────────────────── */}
            {profileLoading ? (
              <View className="items-center py-8">
                <ActivityIndicator size="large" color={colors.primary} />
                <Text style={{ color: colors.mutedForeground }} className="mt-3">
                  Loading your taste profile...
                </Text>
              </View>
            ) : profile ? (
              <>
                {/* AI Summary */}
                {profile.summary ? (
                  <View
                    style={{
                      backgroundColor: withAlpha(colors.primary, 0.08),
                      borderWidth: 1,
                      borderColor: withAlpha(colors.primary, 0.19),
                    }}
                    className="rounded-2xl p-4 mb-5"
                  >
                    <Text
                      style={{ color: colors.foreground, lineHeight: 22 }}
                      className="text-sm"
                    >
                      {profile.summary}
                    </Text>
                  </View>
                ) : null}

                {/* Colors */}
                {profile.colors.length > 0 && (
                  <View className="mb-4">
                    <Text
                      style={{ color: colors.mutedForeground }}
                      className="text-xs font-medium uppercase tracking-wider mb-2"
                    >
                      Colors
                    </Text>
                    <View className="flex-row flex-wrap">
                      {profile.colors.map((c) => (
                        <View
                          key={c.name}
                          style={{
                            backgroundColor: colors.secondary,
                            borderWidth: 1,
                            borderColor: colors.border,
                          }}
                          className="rounded-full px-3 py-1.5 mr-2 mb-2"
                        >
                          <Text style={{ color: colors.foreground }} className="text-sm">
                            {c.name}
                          </Text>
                        </View>
                      ))}
                    </View>
                  </View>
                )}

                {/* Vibes */}
                {profile.vibes.length > 0 && (
                  <View className="mb-4">
                    <Text
                      style={{ color: colors.mutedForeground }}
                      className="text-xs font-medium uppercase tracking-wider mb-2"
                    >
                      Vibes
                    </Text>
                    <View className="flex-row flex-wrap">
                      {profile.vibes.map((v) => (
                        <View
                          key={v.name}
                          style={{ backgroundColor: withAlpha(colors.primary, 0.08) }}
                          className="rounded-full px-3 py-1.5 mr-2 mb-2"
                        >
                          <Text style={{ color: colors.primary }} className="text-sm">
                            {v.name}
                            {v.percentage > 0 ? ` ${v.percentage}%` : ''}
                          </Text>
                        </View>
                      ))}
                    </View>
                  </View>
                )}

                {/* Formality */}
                <View
                  style={{
                    backgroundColor: colors.secondary,
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                  className="rounded-2xl p-4 mb-5"
                >
                  <Text
                    style={{ color: colors.mutedForeground }}
                    className="text-xs font-medium uppercase tracking-wider mb-1"
                  >
                    Formality
                  </Text>
                  <View className="flex-row mt-2 items-center">
                    <Text style={{ color: colors.mutedForeground }} className="text-xs">
                      Casual
                    </Text>
                    <View
                      className="flex-1 h-2 rounded-full mx-2 overflow-hidden"
                      style={{ backgroundColor: withAlpha(colors.primary, 0.13) }}
                    >
                      <View
                        className="h-full rounded-full"
                        style={{
                          backgroundColor: colors.primary,
                          width: `${(profile.formality.avg / 10) * 100}%`,
                        }}
                      />
                    </View>
                    <Text style={{ color: colors.mutedForeground }} className="text-xs">
                      Formal
                    </Text>
                  </View>
                  <Text
                    style={{ color: colors.mutedForeground }}
                    className="text-xs text-center mt-1"
                  >
                    {profile.formality.min} — {profile.formality.max} (avg{' '}
                    {profile.formality.avg})
                  </Text>
                </View>

                {/* Stats */}
                <Text style={{ color: colors.mutedForeground }} className="text-xs text-center mb-5">
                  Based on {profile.stats.signal_count} references
                  {profile.stats.closet_items > 0
                    ? ` + ${profile.stats.closet_items} closet items`
                    : ''}
                </Text>
              </>
            ) : isSyncing ? (
              <View
                style={{
                  backgroundColor: withAlpha(colors.primary, 0.06),
                  borderWidth: 1,
                  borderColor: withAlpha(colors.primary, 0.13),
                }}
                className="rounded-2xl p-6 mb-5 items-center"
              >
                <ActivityIndicator
                  size="large"
                  color={colors.primary}
                  style={{ marginBottom: 16 }}
                />
                <Text
                  style={{ color: colors.foreground }}
                  className="text-base font-semibold mb-2 text-center"
                >
                  Analyzing your Pinterest boards...
                </Text>
                <Text
                  style={{ color: colors.mutedForeground }}
                  className="text-sm text-center"
                >
                  Your taste profile will appear here once the analysis is complete. This usually takes 2–5 minutes.
                </Text>
              </View>
            ) : (
              <View
                style={{
                  backgroundColor: withAlpha(colors.primary, 0.06),
                  borderWidth: 1,
                  borderColor: withAlpha(colors.primary, 0.13),
                }}
                className="rounded-2xl p-6 mb-5 items-center"
              >
                <Text
                  style={{ color: colors.mutedForeground }}
                  className="text-sm text-center"
                >
                  No taste profile yet. Connect Pinterest or upload reference images to get started.
                </Text>
              </View>
            )}

            {/* ── References Grid ─────────────────────────────────── */}
            <View className="mb-5">
              <View className="flex-row items-center justify-between mb-3">
                <Text style={{ color: colors.foreground }} className="font-semibold">
                  Your References ({signalCount})
                </Text>
              </View>

              {signalsLoading ? (
                <ActivityIndicator size="small" color={colors.primary} />
              ) : signals.length > 0 ? (
                <View className="flex-row flex-wrap" style={{ marginHorizontal: -4 }}>
                  {signals.map((signal) => (
                    <TouchableOpacity
                      key={signal.signal_id}
                      onLongPress={() => handleDeleteSignal(signal)}
                      style={{
                        width: '23%',
                        marginHorizontal: '1%',
                        marginBottom: 8,
                        aspectRatio: 1,
                        borderRadius: 12,
                        overflow: 'hidden',
                        backgroundColor: colors.secondary,
                        borderWidth: 1,
                        borderColor: colors.border,
                      }}
                    >
                      {signal.thumbnail ? (
                        <Image
                          source={{ uri: signal.thumbnail }}
                          style={{ width: '100%', height: '100%' }}
                          contentFit="cover"
                        />
                      ) : (
                        <View className="flex-1 items-center justify-center">
                          <Text style={{ color: colors.mutedForeground }} className="text-xs">
                            {(signal.attributes?.vibes?.[0] as string) || 'ref'}
                          </Text>
                        </View>
                      )}
                    </TouchableOpacity>
                  ))}
                </View>
              ) : (
                <Text style={{ color: colors.mutedForeground }} className="text-sm">
                  No references yet.
                </Text>
              )}
            </View>

            {/* ── Mira Style Board Info ────────────────────────────── */}
            {FeatureFlags.ENABLE_STYLE_BOARD && isConnected && (
              <View
                style={{
                  backgroundColor: withAlpha(colors.primary, 0.03137254901960784),
                  borderWidth: 1,
                  borderColor: withAlpha(colors.primary, 0.13),
                }}
                className="rounded-2xl p-4 mb-4"
              >
                <View className="flex-row items-center mb-2">
                  <Info size={16} color={colors.primary} style={{ marginRight: 8 }} />
                  <Text style={{ color: colors.foreground }} className="font-semibold text-sm">
                    Eura Style Board
                  </Text>
                </View>

                {creatingBoard ? (
                  <View className="flex-row items-center">
                    <ActivityIndicator
                      size="small"
                      color={colors.primary}
                      style={{ marginRight: 8 }}
                    />
                    <Text style={{ color: colors.mutedForeground }} className="text-xs">
                      Creating your private Eura Style board on Pinterest...
                    </Text>
                  </View>
                ) : hasMiraBoard ? (
                  <Text style={{ color: colors.mutedForeground }} className="text-xs leading-4">
                    Eura created a private "Eura Style" board on your Pinterest with your top style
                    references. Add or remove pins from that board, then tap Sync Now to update
                    your taste profile.
                  </Text>
                ) : (
                  <View>
                    <Text style={{ color: colors.mutedForeground }} className="text-xs leading-4 mb-2">
                      Eura will create a private "Eura Style" board on your Pinterest seeded with your
                      top references. You can then add or remove pins to refine your style.
                    </Text>
                    <TouchableOpacity
                      onPress={handleCreateBoard}
                      style={{ backgroundColor: colors.primary }}
                      className="rounded-lg py-2 items-center"
                    >
                      <Text
                        style={{ color: colors.primaryForeground }}
                        className="font-medium text-xs"
                      >
                        Create Eura Style Board
                      </Text>
                    </TouchableOpacity>
                  </View>
                )}
              </View>
            )}

            {/* ── Pinterest Status & Actions ──────────────────────── */}
            <View
              style={{
                backgroundColor: colors.secondary,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="rounded-2xl p-4 mb-4"
            >
              <View className="flex-row items-center justify-between mb-3">
                <Text style={{ color: colors.foreground }} className="font-semibold">
                  Pinterest
                </Text>
                <Text style={{ color: colors.mutedForeground }} className="text-sm">
                  {isConnected ? 'Connected' : 'Not connected'}
                </Text>
              </View>

              {lastSynced && !isSyncing && (
                <Text style={{ color: colors.mutedForeground }} className="text-xs mb-3">
                  Last synced: {formatRelativeTime(lastSynced)}
                </Text>
              )}

              {/* Syncing state */}
              {isSyncing && (
                <View className="flex-row items-center mb-3">
                  <ActivityIndicator
                    size="small"
                    color={colors.primary}
                    style={{ marginRight: 8 }}
                  />
                  <Text style={{ color: colors.primary }} className="text-sm font-medium">
                    Syncing...
                  </Text>
                </View>
              )}

              {/* Failure reason */}
              {failureReason && !isSyncing && (
                <View
                  style={{
                    backgroundColor: withAlpha(colors.destructive, 0.08),
                    borderWidth: 1,
                    borderColor: withAlpha(colors.destructive, 0.19),
                  }}
                  className="rounded-xl p-3 mb-3"
                >
                  {failureReason === 'insufficient_scopes' ? (
                    <>
                      <Text
                        style={{ color: colors.destructive }}
                        className="text-sm font-medium mb-1"
                      >
                        Pinterest needs updated permissions
                      </Text>
                      <TouchableOpacity
                        onPress={handleReconnect}
                        style={{ backgroundColor: colors.primary }}
                        className="rounded-lg py-2 items-center mt-2"
                      >
                        <Text
                          style={{ color: colors.primaryForeground }}
                          className="font-medium text-sm"
                        >
                          Reconnect Pinterest
                        </Text>
                      </TouchableOpacity>
                    </>
                  ) : (
                    <Text style={{ color: colors.destructive }} className="text-sm">
                      {failureReason === 'board_deleted'
                        ? 'Eura Style board was deleted on Pinterest. Tap Sync to re-create it.'
                        : 'Sync encountered an error. Please try again.'}
                    </Text>
                  )}
                </View>
              )}

              {/* Action buttons */}
              {isConnected && !isSyncing && (
                <View className="flex-row gap-3">
                  <TouchableOpacity
                    onPress={handleSyncNow}
                    style={{ backgroundColor: colors.primary }}
                    className="flex-1 rounded-xl py-3 flex-row items-center justify-center gap-2"
                  >
                    <RefreshCw size={16} color={colors.primaryForeground} />
                    <Text
                      style={{ color: colors.primaryForeground }}
                      className="font-medium text-sm"
                    >
                      Sync Now
                    </Text>
                  </TouchableOpacity>

                  <TouchableOpacity
                    onPress={handleDisconnect}
                    style={{
                      borderWidth: 1,
                      borderColor: colors.destructive,
                    }}
                    className="flex-1 rounded-xl py-3 flex-row items-center justify-center gap-2"
                  >
                    <Unplug size={16} color={colors.destructive} />
                    <Text
                      style={{ color: colors.destructive }}
                      className="font-medium text-sm"
                    >
                      Disconnect
                    </Text>
                  </TouchableOpacity>
                </View>
              )}

              {!isConnected && (
                <TouchableOpacity
                  onPress={handleReconnect}
                  style={{ backgroundColor: colors.primary }}
                  className="rounded-xl py-3 items-center"
                >
                  <Text
                    style={{ color: colors.primaryForeground }}
                    className="font-semibold"
                  >
                    Connect Pinterest
                  </Text>
                </TouchableOpacity>
              )}
            </View>
          </View>
        </ScrollView>
      </SafeAreaView>

      {/* ── Board Picker Modal ──────────────────────────────────── */}
      <Modal
        visible={showBoardPicker}
        animationType="slide"
        presentationStyle="pageSheet"
        onRequestClose={() => setShowBoardPicker(false)}
      >
        <View style={{ flex: 1, backgroundColor: colors.background }}>
          <SafeAreaView style={{ flex: 1 }}>
            {/* Modal header */}
            <View
              style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
              className="px-4 py-3 flex-row items-center"
            >
              <TouchableOpacity
                onPress={() => setShowBoardPicker(false)}
                className="w-10 h-10 items-center justify-center"
              >
                <X color={colors.foreground} size={24} />
              </TouchableOpacity>
              <Text
                style={{ color: colors.foreground }}
                className="flex-1 text-lg font-semibold text-center"
              >
                Pick your style boards
              </Text>
              <View className="w-10" />
            </View>

            <ScrollView className="flex-1 px-5 pt-4">
              <Text
                style={{ color: colors.mutedForeground }}
                className="text-sm mb-5"
              >
                Eura highlighted boards that look fashion-related. Select up to 5.
              </Text>

              {loadingBoards ? (
                <View className="items-center py-12">
                  <ActivityIndicator color={colors.primary} size="large" />
                  <Text
                    style={{ color: colors.mutedForeground }}
                    className="text-sm mt-3"
                  >
                    Loading your boards...
                  </Text>
                </View>
              ) : availableBoards.length === 0 ? (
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
                    {availableBoards.map((board) => {
                      const isSelected = pickerSelectedIds.has(board.id);
                      return (
                        <TouchableOpacity
                          key={board.id}
                          onPress={() => togglePickerBoard(board.id)}
                          className="w-[48%] mb-3 rounded-2xl overflow-hidden"
                          style={{
                            borderWidth: 2,
                            borderColor: isSelected ? colors.primary : colors.border,
                          }}
                        >
                          <View
                            className="h-24 items-center justify-center"
                            style={{ backgroundColor: colors.secondary }}
                          >
                            {board.cover_image_url ? (
                              <Image
                                source={{ uri: board.cover_image_url }}
                                style={{ width: '100%', height: '100%' }}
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
                            {isSelected && (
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
                    onPress={handlePickerAnalyze}
                    disabled={pickerSelectedIds.size === 0}
                    className="rounded-full h-12 w-full items-center justify-center mb-4"
                    style={{
                      backgroundColor: colors.primary,
                      opacity: pickerSelectedIds.size > 0 ? 1 : 0.4,
                    }}
                  >
                    <Text
                      style={{ color: colors.primaryForeground }}
                      className="font-semibold text-base"
                    >
                      Continue with {pickerSelectedIds.size} board
                      {pickerSelectedIds.size !== 1 ? 's' : ''}
                    </Text>
                  </TouchableOpacity>
                </>
              )}
            </ScrollView>
          </SafeAreaView>
        </View>
      </Modal>
    </View>
  );
}

// ── Helpers ───────────────────────────────────────────────────────

function formatRelativeTime(isoString: string): string {
  try {
    const date = new Date(isoString);
    const now = new Date();
    const diffMs = now.getTime() - date.getTime();
    const diffMins = Math.floor(diffMs / 60000);

    if (diffMins < 1) return 'Just now';
    if (diffMins < 60) return `${diffMins}m ago`;
    const diffHours = Math.floor(diffMins / 60);
    if (diffHours < 24) return `${diffHours}h ago`;
    const diffDays = Math.floor(diffHours / 24);
    if (diffDays < 7) return `${diffDays}d ago`;
    return date.toLocaleDateString();
  } catch {
    return isoString;
  }
}
