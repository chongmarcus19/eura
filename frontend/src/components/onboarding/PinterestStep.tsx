import React, { useState, useEffect, useRef, useCallback } from 'react';
import { View, Text, TouchableOpacity, ActivityIndicator, Alert } from 'react-native';
import { Image } from 'expo-image';
import { ScrollView } from 'react-native';
import Animated, { FadeIn, FadeInDown } from 'react-native-reanimated';
import { MiraOrb } from '../MiraOrb';
import * as pinterestService from '../../services/api/pinterest.service';
import type { Board, TasteProfile } from '../../services/api/pinterest.service';
import { useTheme } from '../../theme/ThemeContext';
import { withAlpha } from '../../utils/withAlpha';

interface PinterestStepProps {
  onComplete: () => void;
  onSkip: () => void;
}

type SubStep = 'connect' | 'boards' | 'results';

const MAX_BOARDS = 5;

export function PinterestStep({ onComplete, onSkip }: PinterestStepProps) {
  const { colors } = useTheme();
  const [subStep, setSubStep] = useState<SubStep>('connect');
  const [isConnecting, setIsConnecting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Board selection state
  const [boards, setBoards] = useState<Board[]>([]);
  const [selectedBoardIds, setSelectedBoardIds] = useState<Set<string>>(new Set());
  const [loadingBoards, setLoadingBoards] = useState(false);

  // Results / polling state
  const [isScanning, setIsScanning] = useState(false);
  const [pinsScanned, setPinsScanned] = useState(0);
  const [profile, setProfile] = useState<TasteProfile | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // On mount: check if onboarding already completed or is in progress
  useEffect(() => {
    checkExistingStatus();
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
  }, []);

  const checkExistingStatus = async () => {
    try {
      const status = await pinterestService.getPinterestStatus();

      if (status.onboarding_completed) {
        // Already done — skip to results
        await loadProfile();
        setPinsScanned(status.pins_scanned_count);
        setSubStep('results');
        return;
      }

      if (status.onboarding_status === 'scanning') {
        // Scan in progress (user closed app mid-scan) — resume polling
        setIsScanning(true);
        setPinsScanned(status.pins_scanned_count);
        setSubStep('results');
        startPolling();
        return;
      }

      if (status.has_pinterest_data && status.onboarding_status === 'pending') {
        // Connected but hasn't started scan — go to board selection
        await loadBoards();
        setSubStep('boards');
      }
    } catch {
      // Not connected, start from connect step
    }
  };

  // ── Connect step ──────────────────────────────────────────────

  const handleConnect = async () => {
    setIsConnecting(true);
    setError(null);
    try {
      await pinterestService.startPinterestAuth();
      // After OAuth redirect, user returns via deep link.
      // We poll status to detect when callback has stored the token.
      waitForConnection();
    } catch (err: any) {
      setError(err.message || 'Failed to connect. Please try again.');
      setIsConnecting(false);
    }
  };

  const waitForConnection = () => {
    // Poll status until pinterest connection appears
    const interval = setInterval(async () => {
      try {
        const status = await pinterestService.getPinterestStatus();
        if (status.has_pinterest_data) {
          clearInterval(interval);
          setIsConnecting(false);
          await loadBoards();
          setSubStep('boards');
        }
      } catch {
        // keep polling
      }
    }, 2000);

    // Safety timeout: 2 minutes
    setTimeout(() => {
      clearInterval(interval);
      setIsConnecting(false);
    }, 120000);
  };

  // ── Board selection step ──────────────────────────────────────

  const loadBoards = async () => {
    setLoadingBoards(true);
    try {
      const fetchedBoards = await pinterestService.getBoards();
      setBoards(fetchedBoards);

      // Pre-select boards with high fashion confidence
      const preSelected = new Set<string>();
      for (const board of fetchedBoards) {
        if (board.fashion_confidence > 0.5 && preSelected.size < MAX_BOARDS) {
          preSelected.add(board.id);
        }
      }
      setSelectedBoardIds(preSelected);
    } catch (err: any) {
      setError(err.message || 'Failed to load boards.');
    } finally {
      setLoadingBoards(false);
    }
  };

  const toggleBoard = (boardId: string) => {
    setSelectedBoardIds((prev) => {
      const next = new Set(prev);
      if (next.has(boardId)) {
        next.delete(boardId);
      } else if (next.size < MAX_BOARDS) {
        next.add(boardId);
      }
      return next;
    });
  };

  const handleStartScan = async () => {
    if (selectedBoardIds.size === 0) return;
    setError(null);

    try {
      await pinterestService.startOnboarding(Array.from(selectedBoardIds));
      setIsScanning(true);
      setSubStep('results');
      startPolling();
    } catch (err: any) {
      setError(err.message || 'Failed to start scan.');
    }
  };

  // ── Results step (polling) ────────────────────────────────────

  const startPolling = () => {
    if (pollRef.current) clearInterval(pollRef.current);

    pollRef.current = setInterval(async () => {
      try {
        const status = await pinterestService.getPinterestStatus();
        setPinsScanned(status.pins_scanned_count);

        if (status.onboarding_completed) {
          setIsScanning(false);
          if (pollRef.current) clearInterval(pollRef.current);
          await loadProfile();
        } else if (status.onboarding_status === 'failed') {
          setIsScanning(false);
          if (pollRef.current) clearInterval(pollRef.current);
          setError('Scan failed. Please try again.');
        }
      } catch {
        // continue polling
      }
    }, 3000);

    // Safety timeout: 3 minutes
    timeoutRef.current = setTimeout(() => {
      if (pollRef.current) clearInterval(pollRef.current);
      if (isScanning) {
        setIsScanning(false);
        checkExistingStatus();
      }
    }, 180000);
  };

  const loadProfile = async () => {
    try {
      const p = await pinterestService.getTasteProfile();
      setProfile(p);
    } catch {
      // Profile may not be ready yet, that's ok
    }
  };

  // ═══════════════════════════════════════════════════════════════
  // RENDER
  // ═══════════════════════════════════════════════════════════════

  // ── Step: Connect ─────────────────────────────────────────────
  if (subStep === 'connect') {
    return (
      <ScrollView className="flex-1 px-6 pt-8" contentContainerStyle={{ flexGrow: 1 }}>
        <Animated.View entering={FadeIn.duration(500)}>
          <Text style={{ color: colors.foreground }} className="text-3xl font-semibold mb-2">
            Jumpstart your style profile
          </Text>
          <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-base mb-8">
            Connect Pinterest so Eura can learn your style from your pins and boards.
          </Text>

          <Animated.View entering={FadeInDown.delay(200).duration(400)}>
            <TouchableOpacity
              onPress={handleConnect}
              disabled={isConnecting}
              className="rounded-2xl p-6 items-center mb-6"
              style={{ backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border }}
            >
              <View className="w-16 h-16 rounded-full items-center justify-center mb-4" style={{ backgroundColor: 'rgba(230, 0, 35, 0.1)' }}>
                <Text className="text-2xl font-bold" style={{ color: '#E60023' }}>P</Text>
              </View>
              {isConnecting ? (
                <ActivityIndicator color="#E60023" />
              ) : (
                <>
                  <Text style={{ color: colors.foreground }} className="text-lg font-semibold mb-1">
                    Connect Pinterest
                  </Text>
                  <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-sm text-center">
                    We'll analyze your style from your saved pins
                  </Text>
                </>
              )}
            </TouchableOpacity>
          </Animated.View>

          {error && (
            <View className="bg-red-50 rounded-2xl p-4 mb-4">
              <Text className="text-sm text-red-600">{error}</Text>
            </View>
          )}

          <Text style={{ color: colors.mutedForeground, opacity: 0.5 }} className="text-sm text-center mb-4">
            You can always connect later in your Profile
          </Text>

          <TouchableOpacity onPress={onSkip}>
            <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-center">Skip for now</Text>
          </TouchableOpacity>
        </Animated.View>
      </ScrollView>
    );
  }

  // ── Step: Board Selection ─────────────────────────────────────
  if (subStep === 'boards') {
    return (
      <ScrollView className="flex-1 px-6 pt-8" contentContainerStyle={{ flexGrow: 1 }}>
        <Animated.View entering={FadeIn.duration(500)}>
          <Text style={{ color: colors.foreground }} className="text-2xl font-semibold mb-1">
            Pick your style boards
          </Text>
          <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-base mb-6">
            Eura highlighted boards that look fashion-related. Select up to {MAX_BOARDS}.
          </Text>

          {loadingBoards ? (
            <View className="items-center py-12">
              <ActivityIndicator color={colors.primary} size="large" />
              <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-sm mt-3">Loading your boards...</Text>
            </View>
          ) : boards.length === 0 ? (
            <View className="items-center py-12">
              <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-base text-center mb-4">
                No boards found on your Pinterest account.
              </Text>
              <TouchableOpacity onPress={onSkip}>
                <Text style={{ color: colors.primary }} className="font-medium">Skip this step</Text>
              </TouchableOpacity>
            </View>
          ) : (
            <>
              {/* Board grid */}
              <View className="flex-row flex-wrap justify-between mb-6">
                {boards.map((board) => {
                  const isSelected = selectedBoardIds.has(board.id);
                  return (
                    <TouchableOpacity
                      key={board.id}
                      onPress={() => toggleBoard(board.id)}
                      className="w-[48%] mb-3 rounded-2xl overflow-hidden"
                      style={{ borderWidth: 2, borderColor: isSelected ? colors.primary : colors.border }}
                    >
                      {/* Cover image or placeholder */}
                      <View className="h-24 items-center justify-center" style={{ backgroundColor: colors.secondary }}>
                        {board.cover_image_url ? (
                          <Image
                            source={{ uri: board.cover_image_url }}
                            style={{ width: '100%', height: '100%' }}
                            contentFit="cover"
                          />
                        ) : (
                          <Text style={{ color: colors.mutedForeground, opacity: 0.2 }} className="text-3xl">P</Text>
                        )}
                        {/* Selection checkmark */}
                        {isSelected && (
                          <View className="absolute top-2 right-2 w-6 h-6 rounded-full items-center justify-center" style={{ backgroundColor: colors.primary }}>
                            <Text className="text-xs font-bold" style={{ color: colors.primaryForeground }}>&#10003;</Text>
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
                        <Text style={{ color: colors.mutedForeground, opacity: 0.5 }} className="text-xs">
                          {board.pin_count} pins
                        </Text>
                      </View>
                    </TouchableOpacity>
                  );
                })}
              </View>

              {error && (
                <View className="bg-red-50 rounded-2xl p-4 mb-4">
                  <Text className="text-sm text-red-600">{error}</Text>
                </View>
              )}

              {/* Analyze button */}
              <TouchableOpacity
                onPress={handleStartScan}
                disabled={selectedBoardIds.size === 0}
                className="rounded-full h-12 w-full items-center justify-center mb-4"
                style={{ backgroundColor: colors.primary, opacity: selectedBoardIds.size > 0 ? 1 : 0.4 }}
              >
                <Text style={{ color: colors.primaryForeground }} className="font-semibold text-base">
                  Analyze My Style ({selectedBoardIds.size} board{selectedBoardIds.size !== 1 ? 's' : ''})
                </Text>
              </TouchableOpacity>

              <TouchableOpacity onPress={onSkip}>
                <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-center mb-4">Skip for now</Text>
              </TouchableOpacity>
            </>
          )}
        </Animated.View>
      </ScrollView>
    );
  }

  // ── Step: Results (loading → profile) ─────────────────────────
  if (subStep === 'results') {
    // Still scanning
    if (isScanning) {
      return (
        <View className="flex-1 items-center justify-center px-6">
          <MiraOrb state="thinking" size="lg" />
          <Text style={{ color: colors.foreground }} className="text-xl font-semibold mt-6">
            Analyzing your pins...
          </Text>
          <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-base mt-2 text-center">
            Eura is learning your style from your Pinterest boards
          </Text>
          {pinsScanned > 0 && (
            <Text style={{ color: colors.primary }} className="text-sm mt-3">
              {pinsScanned} pins processed
            </Text>
          )}
          <ActivityIndicator color={colors.primary} className="mt-4" />
        </View>
      );
    }

    // Profile ready
    return (
      <ScrollView className="flex-1 px-6 pt-8" contentContainerStyle={{ flexGrow: 1 }}>
        <Animated.View entering={FadeIn.duration(500)} className="items-center">
          <View className="w-16 h-16 rounded-full bg-green-100 items-center justify-center mb-4">
            <Text className="text-3xl">&#10003;</Text>
          </View>

          <Text style={{ color: colors.foreground }} className="text-2xl font-semibold mb-2">
            Here's what Eura sees
          </Text>

          {pinsScanned > 0 && (
            <Text style={{ color: colors.mutedForeground, opacity: 0.5 }} className="text-sm mb-4">
              Based on {pinsScanned} pins
            </Text>
          )}

          {profile ? (
            <View className="w-full">
              {/* AI Summary */}
              {profile.summary && (
                <View className="rounded-2xl p-4 mb-4" style={{ backgroundColor: withAlpha(colors.primary, 0.1) }}>
                  <Text style={{ color: colors.foreground, opacity: 0.8 }} className="text-sm leading-5">
                    {profile.summary}
                  </Text>
                </View>
              )}

              {/* Color palette */}
              {profile.colors.length > 0 && (
                <View className="mb-4">
                  <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-sm font-medium mb-2">
                    Your Colors
                  </Text>
                  <View className="flex-row flex-wrap">
                    {profile.colors.map((color) => (
                      <View
                        key={color.name}
                        className="rounded-full px-3 py-1.5 mr-2 mb-2"
                        style={{ backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border }}
                      >
                        <Text style={{ color: colors.foreground }} className="text-sm">{color.name}</Text>
                      </View>
                    ))}
                  </View>
                </View>
              )}

              {/* Vibes */}
              {profile.vibes.length > 0 && (
                <View className="mb-4">
                  <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-sm font-medium mb-2">
                    Your Vibes
                  </Text>
                  <View className="flex-row flex-wrap">
                    {profile.vibes.map((vibe) => (
                      <View
                        key={vibe.name}
                        className="rounded-full px-3 py-1.5 mr-2 mb-2"
                        style={{ backgroundColor: withAlpha(colors.primary, 0.1) }}
                      >
                        <Text style={{ color: colors.primary }} className="text-sm">
                          {vibe.name} {vibe.percentage > 0 && `${vibe.percentage}%`}
                        </Text>
                      </View>
                    ))}
                  </View>
                </View>
              )}

              {/* Formality range */}
              <View className="rounded-2xl p-4 mb-6" style={{ backgroundColor: colors.card, borderWidth: 1, borderColor: colors.border }}>
                <Text style={{ color: colors.mutedForeground, opacity: 0.6 }} className="text-sm font-medium mb-1">
                  Formality Range
                </Text>
                <Text style={{ color: colors.foreground }} className="text-sm">
                  {profile.formality.min} — {profile.formality.max} (avg {profile.formality.avg})
                </Text>
                <View className="flex-row mt-2 items-center">
                  <Text style={{ color: colors.mutedForeground, opacity: 0.4 }} className="text-xs">Casual</Text>
                  <View className="flex-1 h-2 rounded-full mx-2 overflow-hidden" style={{ backgroundColor: colors.secondary }}>
                    <View
                      className="h-full rounded-full"
                      style={{ backgroundColor: colors.primary, width: `${(profile.formality.avg / 10) * 100}%` }}
                    />
                  </View>
                  <Text style={{ color: colors.mutedForeground, opacity: 0.4 }} className="text-xs">Formal</Text>
                </View>
              </View>
            </View>
          ) : (
            <View className="rounded-2xl p-4 w-full mb-6" style={{ backgroundColor: withAlpha(colors.primary, 0.1) }}>
              <Text style={{ color: colors.mutedForeground, opacity: 0.7 }} className="text-sm text-center">
                Pinterest connected! Your taste profile will refine over time.
              </Text>
            </View>
          )}

          <TouchableOpacity
            onPress={onComplete}
            className="rounded-full h-12 w-full items-center justify-center mb-4"
            style={{ backgroundColor: colors.primary }}
          >
            <Text style={{ color: colors.primaryForeground }} className="font-semibold text-base">Continue</Text>
          </TouchableOpacity>
        </Animated.View>
      </ScrollView>
    );
  }

  return null;
}
