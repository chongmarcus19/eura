import React from 'react';
import { View, Text, TouchableOpacity, FlatList, StyleSheet } from 'react-native';
import { Image } from 'expo-image';
import Animated, { FadeIn, FadeOut, FadeInDown } from 'react-native-reanimated';
import { X, Plus } from 'lucide-react-native';
import { CapturedPhoto } from '../hooks/useAddMode';
import { GradeBadge } from './GradeBadge';
import { CaptureShutter } from './CaptureShutter';

const MAX_PHOTOS = 10;

interface AddModeOverlayProps {
  photos: CapturedPhoto[];
  onCapture: () => void;
  onRemovePhoto: (id: string) => void;
  onCommit: () => void;
  onClose: () => void;
}

function PhotoThumbnail({
  photo,
  onRemove,
}: {
  photo: CapturedPhoto;
  onRemove: () => void;
}) {
  return (
    <Animated.View entering={FadeInDown.duration(200)} style={styles.thumbnailContainer}>
      <Image source={{ uri: photo.uri }} style={styles.thumbnailImage} />
      <GradeBadge
        tier={photo.gradeTier}
        label={photo.gradeLabel}
        isGrading={photo.isGrading}
      />
      <TouchableOpacity onPress={onRemove} style={styles.removeButton}>
        <X size={12} color="#FFFFFF" />
      </TouchableOpacity>
    </Animated.View>
  );
}

export function AddModeOverlay({
  photos,
  onCapture,
  onRemovePhoto,
  onCommit,
  onClose,
}: AddModeOverlayProps) {
  const atLimit = photos.length >= MAX_PHOTOS;

  return (
    <Animated.View
      entering={FadeIn.duration(200)}
      exiting={FadeOut.duration(150)}
      style={styles.overlay}
    >
      {/* Top Bar */}
      <View style={styles.topBar}>
        <Text style={styles.title}>Add Items</Text>
        <Text style={styles.counter}>{photos.length}/{MAX_PHOTOS}</Text>
        <TouchableOpacity onPress={onClose} style={styles.closeButton}>
          <X size={20} color="#F7F6F3" />
        </TouchableOpacity>
      </View>

      {/* Hint */}
      <View style={styles.hintContainer}>
        <Text style={styles.hintText}>
          Eura currently adds tops, pants, and shoes. More categories coming soon.
        </Text>
      </View>

      {/* Spacer to push content to bottom */}
      <View style={{ flex: 1 }} />

      {/* Thumbnail Filmstrip */}
      {photos.length > 0 && (
        <View style={styles.filmstripContainer}>
          <FlatList
            data={photos}
            horizontal
            showsHorizontalScrollIndicator={false}
            keyExtractor={(item) => item.id}
            contentContainerStyle={styles.filmstripContent}
            renderItem={({ item }) => (
              <PhotoThumbnail
                photo={item}
                onRemove={() => onRemovePhoto(item.id)}
              />
            )}
          />
        </View>
      )}

      {/* Shutter */}
      <View style={styles.shutterContainer}>
        <CaptureShutter onPress={onCapture} disabled={atLimit} />
      </View>

      {/* Commit Button */}
      {photos.length > 0 && (
        <Animated.View entering={FadeIn.duration(200)} style={styles.commitContainer}>
          <TouchableOpacity onPress={onCommit} style={styles.commitButton}>
            <Plus size={18} color="#F7F6F3" />
            <Text style={styles.commitText}>Add to Closet</Text>
          </TouchableOpacity>
        </Animated.View>
      )}

      {/* Bottom padding */}
      <View style={{ height: 40 }} />
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  overlay: {
    ...StyleSheet.absoluteFillObject,
    zIndex: 50,
    backgroundColor: 'transparent',
  },
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingTop: 70,
    paddingHorizontal: 20,
  },
  title: {
    color: '#F7F6F3',
    fontSize: 20,
    fontWeight: '600',
    flex: 1,
  },
  counter: {
    color: 'rgba(247, 246, 243, 0.6)',
    fontSize: 14,
    fontWeight: '500',
    marginRight: 12,
  },
  closeButton: {
    width: 36,
    height: 36,
    borderRadius: 18,
    backgroundColor: 'rgba(13, 13, 15, 0.5)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  hintContainer: {
    paddingHorizontal: 20,
    paddingTop: 12,
  },
  hintText: {
    color: 'rgba(247, 246, 243, 0.5)',
    fontSize: 13,
    textAlign: 'center',
  },
  filmstripContainer: {
    marginBottom: 20,
  },
  filmstripContent: {
    paddingHorizontal: 16,
    gap: 10,
  },
  thumbnailContainer: {
    width: 64,
    height: 86,
    borderRadius: 10,
    overflow: 'hidden',
    position: 'relative',
    marginBottom: 20,
  },
  thumbnailImage: {
    width: '100%',
    height: '100%',
  },
  removeButton: {
    position: 'absolute',
    top: 4,
    left: 4,
    width: 18,
    height: 18,
    borderRadius: 9,
    backgroundColor: 'rgba(0, 0, 0, 0.6)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  shutterContainer: {
    alignItems: 'center',
    marginBottom: 16,
  },
  commitContainer: {
    paddingHorizontal: 40,
    marginBottom: 8,
  },
  commitButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: '#A2A7F2',
    paddingVertical: 14,
    borderRadius: 30,
    gap: 8,
  },
  commitText: {
    color: '#F7F6F3',
    fontSize: 16,
    fontWeight: '600',
  },
});
