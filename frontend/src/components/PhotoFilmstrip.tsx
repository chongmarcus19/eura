import React, { useState, useEffect } from 'react';
import { View, FlatList, TouchableOpacity, Text, StyleSheet } from 'react-native';
import { Image } from 'expo-image';
import { X, ShoppingBag, ChevronUp, MessageCircle } from 'lucide-react-native';
import Animated, { FadeIn, FadeOut, SlideInDown, SlideOutDown } from 'react-native-reanimated';
import { GradeBadge } from './GradeBadge';
import type { CapturedPhoto } from '../hooks/useAddMode';

const MAX_PHOTOS = 10;

interface PhotoFilmstripProps {
  photos: CapturedPhoto[];
  onRemovePhoto: (id: string) => void;
  onCommit: () => void;
  onShowEura: () => void;
  onClear: () => void;
  isAutoStable?: boolean;
}

export function PhotoFilmstrip({ photos, onRemovePhoto, onCommit, onShowEura, onClear, isAutoStable }: PhotoFilmstripProps) {
  const [expanded, setExpanded] = useState(false);

  // Auto-collapse when all photos are removed
  useEffect(() => {
    if (photos.length === 0) {
      setExpanded(false);
    }
  }, [photos.length]);

  if (photos.length === 0) return null;

  const lastPhoto = photos[photos.length - 1];

  // Collapsed: small badge below "+" button
  if (!expanded) {
    return (
      <Animated.View
        entering={FadeIn.duration(200)}
        exiting={FadeOut.duration(150)}
        style={styles.badge}
      >
        <TouchableOpacity
          onPress={() => setExpanded(true)}
          style={styles.badgeTouchable}
          activeOpacity={0.8}
        >
          <Image source={{ uri: lastPhoto.uri }} style={styles.badgeThumbnail} />
          <View style={styles.badgeCountContainer}>
            <Text style={styles.badgeCount}>{photos.length}</Text>
          </View>
        </TouchableOpacity>
      </Animated.View>
    );
  }

  // Expanded: floating panel
  return (
    <Animated.View
      entering={SlideInDown.duration(250).springify().damping(18)}
      exiting={SlideOutDown.duration(200)}
      style={styles.panel}
    >
      {/* Header */}
      <View style={styles.panelHeader}>
        <Text style={styles.counter}>{photos.length}/{MAX_PHOTOS}</Text>
        <View style={styles.headerActions}>
          <TouchableOpacity onPress={onClear} style={styles.clearButton}>
            <Text style={styles.clearText}>Clear</Text>
          </TouchableOpacity>
          <TouchableOpacity onPress={() => setExpanded(false)} style={styles.collapseButton}>
            <ChevronUp color="#F7F6F3" size={14} />
          </TouchableOpacity>
        </View>
      </View>

      {/* Filmstrip */}
      <FlatList
        data={photos}
        horizontal
        showsHorizontalScrollIndicator={false}
        keyExtractor={(item) => item.id}
        contentContainerStyle={styles.filmstrip}
        renderItem={({ item }) => (
          <View style={styles.thumbnailWrapper}>
            <View style={styles.thumbnailContainer}>
              <Image source={{ uri: item.uri }} style={styles.thumbnail} />
              <GradeBadge
                tier={item.gradeTier}
                label={item.gradeLabel}
                isGrading={item.isGrading}
              />
              <TouchableOpacity
                onPress={() => onRemovePhoto(item.id)}
                style={styles.removeButton}
              >
                <X color="#F7F6F3" size={10} />
              </TouchableOpacity>
            </View>
          </View>
        )}
      />

      {/* Done scanning prompt */}
      {isAutoStable && (
        <View style={styles.stablePrompt}>
          <Text style={styles.stableText}>Done scanning?</Text>
        </View>
      )}

      {/* Destination buttons */}
      <View style={styles.destinationRow}>
        <TouchableOpacity onPress={onCommit} style={[styles.commitButton, isAutoStable && styles.commitButtonHighlight]}>
          <ShoppingBag color="#F7F6F3" size={16} />
          <Text style={styles.commitText}>Add to Closet</Text>
        </TouchableOpacity>
        <TouchableOpacity onPress={onShowEura} style={styles.showEuraButton}>
          <MessageCircle color="#F7F6F3" size={16} />
          <Text style={styles.commitText}>Show Eura</Text>
        </TouchableOpacity>
      </View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  // Collapsed badge
  badge: {
    position: 'absolute',
    top: 120,
    right: 16,
    zIndex: 60,
  },
  badgeTouchable: {
    width: 48,
    height: 48,
    borderRadius: 24,
    backgroundColor: '#F5F5F5',
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1.5,
    borderColor: 'rgba(162, 167, 242, 0.5)',
  },
  badgeThumbnail: {
    width: 44,
    height: 44,
    borderRadius: 22,
  },
  badgeCountContainer: {
    position: 'absolute',
    top: -4,
    right: -4,
    minWidth: 20,
    height: 20,
    borderRadius: 10,
    backgroundColor: 'rgba(162, 167, 242, 0.95)',
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 5,
  },
  badgeCount: {
    color: '#F7F6F3',
    fontSize: 11,
    fontWeight: '700',
  },

  // Expanded panel
  panel: {
    position: 'absolute',
    top: 120,
    left: 16,
    right: 16,
    zIndex: 60,
    backgroundColor: 'rgba(13, 13, 15, 0.75)',
    borderRadius: 16,
    padding: 12,
    borderWidth: 1,
    borderColor: 'rgba(255, 255, 255, 0.1)',
  },
  panelHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 8,
  },
  counter: {
    color: '#F7F6F3',
    fontSize: 12,
    fontWeight: '600',
    opacity: 0.7,
  },
  headerActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  clearButton: {
    paddingHorizontal: 8,
    paddingVertical: 4,
  },
  clearText: {
    color: 'rgba(247, 246, 243, 0.6)',
    fontSize: 12,
    fontWeight: '500',
  },
  collapseButton: {
    width: 28,
    height: 28,
    borderRadius: 14,
    backgroundColor: 'rgba(255, 255, 255, 0.1)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  filmstrip: {
    gap: 8,
    paddingBottom: 4,
  },
  thumbnailWrapper: {
    paddingBottom: 4,
  },
  thumbnailContainer: {
    width: 56,
    height: 56,
    borderRadius: 10,
    overflow: 'hidden',
    borderWidth: 1.5,
    borderColor: 'rgba(255, 255, 255, 0.2)',
    backgroundColor: '#F5F5F5',
  },
  thumbnail: {
    width: '100%',
    height: '100%',
  },
  removeButton: {
    position: 'absolute',
    top: 2,
    left: 2,
    width: 18,
    height: 18,
    borderRadius: 9,
    backgroundColor: 'rgba(13, 13, 15, 0.7)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  destinationRow: {
    flexDirection: 'row',
    gap: 8,
    marginTop: 8,
  },
  commitButton: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    backgroundColor: 'rgba(162, 167, 242, 0.9)',
    borderRadius: 12,
    paddingVertical: 10,
  },
  showEuraButton: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    backgroundColor: 'rgba(255, 255, 255, 0.15)',
    borderRadius: 12,
    paddingVertical: 10,
    borderWidth: 1,
    borderColor: 'rgba(255, 255, 255, 0.2)',
  },
  commitText: {
    color: '#F7F6F3',
    fontSize: 14,
    fontWeight: '600',
  },
  stablePrompt: {
    alignItems: 'center',
    paddingVertical: 4,
  },
  stableText: {
    color: 'rgba(162, 167, 242, 0.9)',
    fontSize: 12,
    fontWeight: '600',
  },
  commitButtonHighlight: {
    backgroundColor: 'rgba(162, 167, 242, 1)',
  },
});
