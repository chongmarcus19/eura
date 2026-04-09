import React from 'react';
import {
  View,
  Text,
  TouchableOpacity,
  ActivityIndicator,
  ScrollView,
  FlatList,
  useWindowDimensions,
} from 'react-native';
import { Image } from 'expo-image';
import Animated, { SlideInDown, SlideOutDown } from 'react-native-reanimated';
import { GestureDetector, Gesture } from 'react-native-gesture-handler';
import { runOnJS } from 'react-native-reanimated';
import { X, Calendar } from 'lucide-react-native';
import { format } from 'date-fns';
import { useTheme } from '../../theme/ThemeContext';
import { CalendarGrid } from '../CalendarGrid';
import type { OutfitItem, OutfitGroup } from '../../hooks/useEuraSidecar';

export interface OutfitCarouselProps {
  /** The currently displayed outfit items (single-outfit mode) */
  displayedOutfit: OutfitItem[] | null;
  /** Active page items (multi or single) */
  activeDisplayedOutfit: OutfitItem[] | null;
  /** Whether outfit data is loading */
  isOutfitLoading: boolean;
  /** Whether outfit loading timed out (incomplete results) */
  outfitLoadingTimedOut: boolean;
  /** Current outfit from LiveKit (used to gate loading indicator) */
  currentOutfit: OutfitItem[] | null;
  /** Interaction mode */
  interactionMode: 'voice' | 'text';

  // Multi-outfit
  isMultiOutfit: boolean;
  outfitGroups: OutfitGroup[] | null;
  activeOutfitIndex: number;
  setActiveOutfitIndex: (index: number) => void;

  // Save state machine
  effectiveSaveState: 'idle' | 'saved' | 'scheduled';
  effectiveSavedOutfitId: string | null;
  effectiveVisualizedImage: string | null;
  effectiveScheduledDate: string | null;
  effectiveOutcomeRecorded: string | null;

  // Save/schedule actions
  isSavingOutfit: boolean;
  isScheduling: boolean;
  isVisualizingOutfit: boolean;

  onSaveOutfit: () => void;
  onScheduleToday: () => void;
  onScheduleDate: (date: Date) => void;
  onOutcome: (outcome: 'wore' | 'tweaked' | 'rejected') => void;
  onDismiss: () => void;
  onRetryGeneration?: () => void;

  // Date picker
  showDatePicker: boolean;
  setShowDatePicker: (show: boolean) => void;
  datePickerMonth: Date;
  setDatePickerMonth: (month: Date) => void;

  // Auto-dismiss timer
  clearAutoDismissTimer: () => void;
}

export function OutfitCarousel({
  displayedOutfit,
  activeDisplayedOutfit,
  isOutfitLoading,
  outfitLoadingTimedOut,
  currentOutfit,
  interactionMode,
  isMultiOutfit,
  outfitGroups,
  activeOutfitIndex,
  setActiveOutfitIndex,
  effectiveSaveState,
  effectiveVisualizedImage,
  effectiveScheduledDate,
  effectiveOutcomeRecorded,
  isSavingOutfit,
  isScheduling,
  onSaveOutfit,
  onScheduleToday,
  onScheduleDate,
  onOutcome,
  onDismiss,
  onRetryGeneration,
  showDatePicker,
  setShowDatePicker,
  datePickerMonth,
  setDatePickerMonth,
  clearAutoDismissTimer,
}: OutfitCarouselProps) {
  const { colors } = useTheme();
  const { width: screenWidth } = useWindowDimensions();

  // Swipe down gesture to dismiss outfit
  const swipeDown = Gesture.Pan()
    .activeOffsetY(10)
    .failOffsetY(-10)
    .onEnd((event) => {
      if (event.translationY > 100 && event.velocityY > 500) {
        runOnJS(onDismiss)();
      }
    });

  const hasOutfit =
    (displayedOutfit && displayedOutfit.length > 0) ||
    (isMultiOutfit && outfitGroups && outfitGroups.length > 0 && outfitGroups.some(g => g.items.length > 0));

  return (
    <>
      {/* Outfit Loading State */}
      {interactionMode === 'voice' && isOutfitLoading && !currentOutfit && (
        <Animated.View
          entering={SlideInDown.duration(400)}
          exiting={SlideOutDown.duration(300)}
          style={{
            position: 'absolute',
            bottom: 0,
            left: 0,
            right: 0,
            backgroundColor: colors.card,
            borderTopLeftRadius: 24,
            borderTopRightRadius: 24,
            paddingTop: 40,
            paddingBottom: 60,
            paddingHorizontal: 20,
            zIndex: 30,
            shadowColor: '#000',
            shadowOffset: { width: 0, height: -4 },
            shadowOpacity: 0.3,
            shadowRadius: 12,
            elevation: 10,
            alignItems: 'center',
            justifyContent: 'center',
          }}
        >
          <ActivityIndicator size="large" color={colors.foreground} />
          <Text
            style={{
              color: colors.mutedForeground,
              fontSize: 14,
              marginTop: 16,
            }}
          >
            Putting your outfit together...
          </Text>
        </Animated.View>
      )}

      {/* Timeout notice — shown when outfit loading timed out */}
      {outfitLoadingTimedOut && (
        <View style={{ position: 'absolute', bottom: hasOutfit ? 0 : '40%', left: 0, right: 0, zIndex: 40, alignItems: 'center', paddingBottom: 4 }}>
          <Text style={{ color: colors.mutedForeground, fontSize: 12 }}>
            {hasOutfit ? 'Some outfit options couldn\'t be loaded' : 'Outfit generation timed out'}
          </Text>
          {!hasOutfit && onRetryGeneration && (
            <TouchableOpacity
              onPress={onRetryGeneration}
              style={{ marginTop: 12, backgroundColor: colors.primary, paddingHorizontal: 20, paddingVertical: 10, borderRadius: 20 }}
            >
              <Text style={{ color: colors.primaryForeground, fontWeight: '600', fontSize: 14 }}>Try Again</Text>
            </TouchableOpacity>
          )}
        </View>
      )}

      {/* Outfit Preview Section */}
      {hasOutfit && (
        <Animated.View
          entering={SlideInDown.duration(400)}
          exiting={SlideOutDown.duration(300)}
          style={{
            position: 'absolute',
            bottom: 0,
            left: 0,
            right: 0,
            backgroundColor: colors.card,
            borderTopLeftRadius: 24,
            borderTopRightRadius: 24,
            paddingTop: 0,
            paddingBottom: 40,
            zIndex: 30,
            shadowColor: '#000',
            shadowOffset: { width: 0, height: -4 },
            shadowOpacity: 0.3,
            shadowRadius: 12,
            elevation: 10,
          }}
        >
          {/* Drag Handle */}
          <GestureDetector gesture={swipeDown}>
            <View style={{ alignItems: 'center', paddingVertical: 12 }}>
              <View
                style={{
                  width: 40,
                  height: 5,
                  borderRadius: 3,
                  backgroundColor: colors.muted,
                }}
              />
            </View>
          </GestureDetector>

          {/* Close Button */}
          <TouchableOpacity
            onPress={onDismiss}
            style={{
              position: 'absolute',
              top: 16,
              right: 16,
              width: 32,
              height: 32,
              borderRadius: 16,
              backgroundColor: colors.secondary,
              alignItems: 'center',
              justifyContent: 'center',
              zIndex: 10,
            }}
            accessibilityRole="button"
            accessibilityLabel="Dismiss outfit"
          >
            <X size={18} color={colors.foreground} />
          </TouchableOpacity>

          <Text
            style={{
              color: colors.foreground,
              fontSize: 18,
              fontWeight: '600',
              marginBottom: isMultiOutfit ? 8 : 16,
              paddingHorizontal: 20,
            }}
          >
            {isMultiOutfit && outfitGroups
              ? outfitGroups[activeOutfitIndex]?.label || 'Your Outfit'
              : 'Your Outfit'}
          </Text>

          {/* Dot indicators for multi-outfit */}
          {isMultiOutfit && outfitGroups && (
            <View
              style={{
                flexDirection: 'row',
                justifyContent: 'center',
                gap: 8,
                marginBottom: 12,
              }}
            >
              {outfitGroups.map((group, i) => (
                <View
                  key={i}
                  style={{
                    width: i === activeOutfitIndex ? 20 : 8,
                    height: 8,
                    borderRadius: 4,
                    backgroundColor:
                      i === activeOutfitIndex
                        ? colors.primary
                        : colors.mutedForeground,
                    opacity: group.isComplete
                      ? i === activeOutfitIndex
                        ? 1
                        : 0.4
                      : 0.2,
                  }}
                />
              ))}
            </View>
          )}

          <ScrollView
            showsVerticalScrollIndicator={false}
            contentContainerStyle={{
              paddingBottom: 10,
              paddingHorizontal: isMultiOutfit ? 0 : 20,
            }}
          >
            {/* Outfit Items */}
            {isMultiOutfit && outfitGroups ? (
              <MultiOutfitPager
                outfitGroups={outfitGroups}
                activeOutfitIndex={activeOutfitIndex}
                setActiveOutfitIndex={setActiveOutfitIndex}
                screenWidth={screenWidth}
              />
            ) : (
              <SingleOutfitGrid items={activeDisplayedOutfit} />
            )}

            {/* Remaining content with padding when multi-outfit */}
            <View style={{ paddingHorizontal: isMultiOutfit ? 20 : 0 }}>
              {/* Visualization Display */}
              {effectiveVisualizedImage && (
                <VisualizedImageDisplay image={effectiveVisualizedImage} />
              )}

              {/* Action Buttons */}
              <OutfitActions
                effectiveSaveState={effectiveSaveState}
                effectiveScheduledDate={effectiveScheduledDate}
                effectiveOutcomeRecorded={effectiveOutcomeRecorded}
                isSavingOutfit={isSavingOutfit}
                isScheduling={isScheduling}
                onSaveOutfit={onSaveOutfit}
                onScheduleToday={onScheduleToday}
                onOutcome={onOutcome}
                onDismiss={onDismiss}
                showDatePicker={showDatePicker}
                setShowDatePicker={setShowDatePicker}
                clearAutoDismissTimer={clearAutoDismissTimer}
              />

              {/* Calendar date picker */}
              {showDatePicker && (
                <View
                  style={{
                    marginTop: 12,
                    backgroundColor: colors.card,
                    borderWidth: 1,
                    borderColor: colors.border,
                    borderRadius: 16,
                    padding: 12,
                  }}
                >
                  <CalendarGrid
                    currentMonth={datePickerMonth}
                    selectedDate={null}
                    onSelectDate={onScheduleDate}
                    onMonthChange={setDatePickerMonth}
                    showNavigation
                  />
                </View>
              )}
            </View>
          </ScrollView>
        </Animated.View>
      )}
    </>
  );
}

// --- Sub-components ---

function MultiOutfitPager({
  outfitGroups,
  activeOutfitIndex,
  setActiveOutfitIndex,
  screenWidth,
}: {
  outfitGroups: OutfitGroup[];
  activeOutfitIndex: number;
  setActiveOutfitIndex: (index: number) => void;
  screenWidth: number;
}) {
  const { colors } = useTheme();

  return (
    <FlatList
      horizontal
      snapToInterval={screenWidth}
      snapToAlignment="start"
      decelerationRate="fast"
      showsHorizontalScrollIndicator={false}
      nestedScrollEnabled
      data={outfitGroups}
      keyExtractor={(_, i) => `outfit-page-${i}`}
      style={{ marginBottom: 20 }}
      onScroll={(e) => {
        const index = Math.round(
          e.nativeEvent.contentOffset.x / screenWidth,
        );
        const clamped = Math.max(
          0,
          Math.min(index, outfitGroups.length - 1),
        );
        if (clamped !== activeOutfitIndex) {
          setActiveOutfitIndex(clamped);
        }
      }}
      scrollEventThrottle={16}
      getItemLayout={(_, index) => ({
        length: screenWidth,
        offset: screenWidth * index,
        index,
      })}
      renderItem={({ item: group }) => (
        <View style={{ width: screenWidth, paddingHorizontal: 20 }}>
          {group.isComplete ? (
            <View style={{ flexDirection: 'row', gap: 12 }}>
              {group.items.map((item, idx) => (
                <OutfitItemCard
                  key={`${item.item_id}-${idx}`}
                  item={item}
                />
              ))}
            </View>
          ) : (
            <View style={{ flexDirection: 'row', gap: 12 }}>
              {Array.from({ length: group.items.length || 3 }).map(
                (_, idx) => {
                  const loadedItem = group.items[idx];
                  return (
                    <View key={idx} style={{ flex: 1, alignItems: 'center' }}>
                      <View
                        style={{
                          width: '100%',
                          aspectRatio: 3 / 4,
                          borderRadius: 16,
                          backgroundColor: colors.secondary,
                          overflow: 'hidden',
                          marginBottom: 8,
                        }}
                      >
                        {loadedItem?.image ? (
                          <Image
                            source={{
                              uri: `data:image/jpeg;base64,${loadedItem.image}`,
                            }}
                            style={{ width: '100%', height: '100%' }}
                            contentFit="cover"
                          />
                        ) : (
                          <ActivityIndicator
                            color={colors.mutedForeground}
                            style={{ flex: 1 }}
                          />
                        )}
                      </View>
                      <Text
                        style={{
                          color: colors.foreground,
                          fontSize: 13,
                          fontWeight: '500',
                          textAlign: 'center',
                        }}
                        numberOfLines={2}
                      >
                        {loadedItem?.display_name || ''}
                      </Text>
                    </View>
                  );
                },
              )}
            </View>
          )}
        </View>
      )}
    />
  );
}

function OutfitItemCard({ item }: { item: OutfitItem }) {
  const { colors } = useTheme();

  return (
    <View style={{ flex: 1, alignItems: 'center' }} accessibilityLabel={item.display_name || 'Outfit item'}>
      <View
        style={{
          width: '100%',
          aspectRatio: 3 / 4,
          borderRadius: 16,
          backgroundColor: colors.secondary,
          overflow: 'hidden',
          marginBottom: 8,
        }}
      >
        {item.image ? (
          <Image
            source={{ uri: `data:image/jpeg;base64,${item.image}` }}
            style={{ width: '100%', height: '100%' }}
            contentFit="cover"
          />
        ) : (
          <View
            style={{
              flex: 1,
              alignItems: 'center',
              justifyContent: 'center',
              padding: 8,
            }}
          >
            <Text
              style={{
                color: colors.mutedForeground,
                fontSize: 12,
                textAlign: 'center',
              }}
              numberOfLines={3}
            >
              {item.display_name}
            </Text>
          </View>
        )}
      </View>
      <Text
        style={{
          color: colors.foreground,
          fontSize: 13,
          fontWeight: '500',
          textAlign: 'center',
        }}
        numberOfLines={2}
      >
        {item.display_name}
      </Text>
    </View>
  );
}

function SingleOutfitGrid({ items }: { items: OutfitItem[] | null }) {
  const { colors } = useTheme();

  return (
    <View style={{ flexDirection: 'row', gap: 12, marginBottom: 20 }}>
      {(items || []).map((item, index) => (
        <OutfitItemCard key={`${item.item_id}-${index}`} item={item} />
      ))}
    </View>
  );
}

function VisualizedImageDisplay({ image }: { image: string }) {
  const { colors } = useTheme();

  return (
    <View style={{ marginBottom: 20 }}>
      <Text
        style={{
          color: colors.foreground,
          fontSize: 16,
          fontWeight: '600',
          marginBottom: 12,
        }}
        accessibilityRole="header"
      >
        Composed Outfit
      </Text>
      <View
        style={{
          width: '100%',
          aspectRatio: 3 / 4,
          borderRadius: 20,
          backgroundColor: colors.secondary,
          overflow: 'hidden',
        }}
      >
        <Image
          source={{ uri: `data:image/png;base64,${image}` }}
          style={{ width: '100%', height: '100%' }}
          contentFit="contain"
        />
      </View>
    </View>
  );
}

function OutfitActions({
  effectiveSaveState,
  effectiveScheduledDate,
  effectiveOutcomeRecorded,
  isSavingOutfit,
  isScheduling,
  onSaveOutfit,
  onScheduleToday,
  onOutcome,
  onDismiss,
  showDatePicker: _showDatePicker,
  setShowDatePicker,
  clearAutoDismissTimer,
}: {
  effectiveSaveState: 'idle' | 'saved' | 'scheduled';
  effectiveScheduledDate: string | null;
  effectiveOutcomeRecorded: string | null;
  isSavingOutfit: boolean;
  isScheduling: boolean;
  onSaveOutfit: () => void;
  onScheduleToday: () => void;
  onOutcome: (outcome: 'wore' | 'tweaked' | 'rejected') => void;
  onDismiss: () => void;
  showDatePicker: boolean;
  setShowDatePicker: (show: boolean) => void;
  clearAutoDismissTimer: () => void;
}) {
  const { colors } = useTheme();

  return (
    <>
      {effectiveSaveState === 'idle' && (
        <View style={{ flexDirection: 'row', gap: 10 }}>
          <TouchableOpacity
            onPress={onSaveOutfit}
            disabled={isSavingOutfit}
            style={{
              flex: 1,
              backgroundColor: colors.secondary,
              paddingVertical: 14,
              borderRadius: 12,
              alignItems: 'center',
              opacity: isSavingOutfit ? 0.6 : 1,
              flexDirection: 'row',
              justifyContent: 'center',
            }}
            accessibilityRole="button"
            accessibilityLabel={isSavingOutfit ? 'Saving outfit' : 'Save outfit'}
          >
            {isSavingOutfit && (
              <ActivityIndicator
                size="small"
                color={colors.foreground}
                style={{ marginRight: 8 }}
              />
            )}
            <Text
              style={{
                color: colors.foreground,
                fontWeight: '600',
                fontSize: 15,
              }}
            >
              {isSavingOutfit ? 'Saving...' : 'Save'}
            </Text>
          </TouchableOpacity>
        </View>
      )}

      {effectiveSaveState === 'saved' && (
        <View style={{ gap: 12 }}>
          <Text
            style={{
              color: colors.foreground,
              fontWeight: '600',
              fontSize: 16,
              textAlign: 'center',
            }}
          >
            {'\u2713'} Saved
          </Text>
          <View style={{ flexDirection: 'row', gap: 10 }}>
            <TouchableOpacity
              onPress={onScheduleToday}
              disabled={isScheduling}
              style={{
                flex: 1,
                backgroundColor: colors.primary,
                paddingVertical: 14,
                borderRadius: 12,
                alignItems: 'center',
                flexDirection: 'row',
                justifyContent: 'center',
                gap: 8,
                opacity: isScheduling ? 0.6 : 1,
              }}
              accessibilityRole="button"
              accessibilityLabel={isScheduling ? 'Scheduling outfit' : 'Schedule outfit for today'}
            >
              {isScheduling ? (
                <ActivityIndicator
                  size="small"
                  color={colors.primaryForeground}
                />
              ) : (
                <Calendar size={18} color={colors.primaryForeground} />
              )}
              <Text
                style={{
                  color: colors.primaryForeground,
                  fontWeight: '600',
                  fontSize: 15,
                }}
              >
                {isScheduling ? 'Scheduling...' : 'Schedule'}
              </Text>
            </TouchableOpacity>

            <TouchableOpacity
              onPress={onDismiss}
              style={{
                flex: 1,
                backgroundColor: colors.secondary,
                paddingVertical: 14,
                borderRadius: 12,
                alignItems: 'center',
              }}
              accessibilityRole="button"
              accessibilityLabel="Done"
            >
              <Text
                style={{
                  color: colors.foreground,
                  fontWeight: '600',
                  fontSize: 15,
                }}
              >
                Done
              </Text>
            </TouchableOpacity>
          </View>

          {/* Outcome buttons */}
          {effectiveOutcomeRecorded ? (
            <Text
              style={{
                color: colors.mutedForeground,
                fontSize: 13,
                textAlign: 'center',
              }}
            >
              {effectiveOutcomeRecorded === 'wore'
                ? 'Marked as worn'
                : effectiveOutcomeRecorded === 'tweaked'
                  ? 'Marked as tweaked'
                  : 'Passed'}
            </Text>
          ) : (
            <View
              style={{
                flexDirection: 'row',
                gap: 8,
                justifyContent: 'center',
              }}
            >
              {(['wore', 'tweaked', 'rejected'] as const).map((outcome) => (
                <TouchableOpacity
                  key={outcome}
                  onPress={() => onOutcome(outcome)}
                  style={{
                    paddingVertical: 8,
                    paddingHorizontal: 16,
                    borderRadius: 20,
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                  accessibilityRole="button"
                  accessibilityLabel={outcome === 'wore' ? 'Wore it' : outcome === 'tweaked' ? 'Tweaked it' : 'Pass'}
                >
                  <Text style={{ color: colors.foreground, fontSize: 13 }}>
                    {outcome === 'wore'
                      ? 'Wore it'
                      : outcome === 'tweaked'
                        ? 'Tweaked it'
                        : 'Pass'}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
          )}
        </View>
      )}

      {effectiveSaveState === 'scheduled' && (
        <View style={{ gap: 8, alignItems: 'center' }}>
          <Text
            style={{
              color: colors.foreground,
              fontWeight: '600',
              fontSize: 16,
            }}
          >
            {'\u2713'} Scheduled for
          </Text>
          <Text
            style={{
              color: colors.primary,
              fontWeight: '600',
              fontSize: 16,
            }}
          >
            {effectiveScheduledDate === format(new Date(), 'yyyy-MM-dd')
              ? `Today, ${format(new Date(), 'MMM d')}`
              : effectiveScheduledDate
                ? format(
                    new Date(effectiveScheduledDate + 'T12:00:00'),
                    'EEE, MMM d',
                  )
                : ''}
          </Text>
          <TouchableOpacity
            onPress={() => {
              clearAutoDismissTimer();
              setShowDatePicker(true);
            }}
            style={{ marginTop: 4 }}
            accessibilityRole="button"
            accessibilityLabel="Change scheduled date"
          >
            <Text
              style={{
                color: colors.mutedForeground,
                fontSize: 14,
                textDecorationLine: 'underline',
              }}
            >
              Change Date
            </Text>
          </TouchableOpacity>
        </View>
      )}
    </>
  );
}
