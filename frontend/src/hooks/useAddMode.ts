import { useState, useCallback } from 'react';
import * as FileSystem from 'expo-file-system/legacy';
import { gradePhoto, PhotoGradeMetric } from '../services/api/photoGrading.service';
import { analyzeAndAddItems } from '../services/api/closet.service';
import { logDailySnap } from '../services/api/dailySnap.service';
import type { BackgroundProcessing } from '../components/AddModePill';

const MAX_PHOTOS = 10;

export interface CapturedPhoto {
  id: string;
  uri: string;
  gradeScore: number | null;
  gradeLabel: string | null;
  gradeTier: 'good' | 'okay' | 'poor' | null;
  isGrading: boolean;
}

function getGradeLabel(metrics: Record<string, PhotoGradeMetric>): string | null {
  const metricLabels: Record<string, string> = {
    blur: 'Blurry',
    lighting: 'Dim lighting',
    resolution: 'Low resolution',
  };
  let worstKey = '';
  let worstScore = 100;
  for (const [key, val] of Object.entries(metrics)) {
    if (val.score !== null && val.score < worstScore) {
      worstScore = val.score;
      worstKey = key;
    }
  }
  if (worstScore >= 80) return null;
  return metricLabels[worstKey] || 'Poor quality';
}

function getGradeTier(score: number): 'good' | 'okay' | 'poor' {
  if (score >= 80) return 'good';
  if (score >= 50) return 'okay';
  return 'poor';
}

export interface UseAddModeReturn {
  photos: CapturedPhoto[];
  canCapture: boolean;
  addPhoto: (uri: string) => void;
  removePhoto: (id: string) => void;
  commitPhotos: () => void;
  getPhotosBase64: () => Promise<{ photos: { uri: string; base64: string }[]; skipped: number }>;
  clearPhotos: () => void;
  backgroundProcessing: BackgroundProcessing;
  dismissPill: () => void;
}

export interface UseAddModeOptions {
  /** Called after each successful analyzeAndAddItems call with returned items. */
  onItemsAdded?: (items: import('../services/api/types').ClothingItem[]) => void;
}

export function useAddMode(options?: UseAddModeOptions): UseAddModeReturn {
  const [photos, setPhotos] = useState<CapturedPhoto[]>([]);
  const [backgroundProcessing, setBackgroundProcessing] = useState<BackgroundProcessing>({
    isActive: false,
    totalPhotos: 0,
    completedPhotos: 0,
    totalItemsAdded: 0,
    failedPhotos: 0,
    status: 'processing',
  });

  const canCapture = photos.length < MAX_PHOTOS && !backgroundProcessing.isActive;

  const addPhoto = useCallback((uri: string) => {
    const photoId = `photo-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    const newPhoto: CapturedPhoto = {
      id: photoId,
      uri,
      gradeScore: null,
      gradeLabel: null,
      gradeTier: null,
      isGrading: true,
    };

    setPhotos((prev) => [...prev, newPhoto]);

    // Fire-and-forget grading
    (async () => {
      try {
        const base64 = await FileSystem.readAsStringAsync(uri, {
          encoding: FileSystem.EncodingType.Base64,
        });
        const gradeResult = await gradePhoto(base64);
        const label = getGradeLabel(gradeResult.metrics);
        const tier = getGradeTier(gradeResult.score);

        setPhotos((prev) =>
          prev.map((p) =>
            p.id === photoId
              ? {
                  ...p,
                  gradeScore: gradeResult.score,
                  gradeLabel: label,
                  gradeTier: tier,
                  isGrading: false,
                }
              : p
          )
        );
      } catch {
        setPhotos((prev) =>
          prev.map((p) => (p.id === photoId ? { ...p, isGrading: false } : p))
        );
      }
    })();
  }, []);

  const removePhoto = useCallback((id: string) => {
    setPhotos((prev) => {
      const photo = prev.find((p) => p.id === id);
      if (photo) {
        FileSystem.deleteAsync(photo.uri, { idempotent: true }).catch(() => {});
      }
      return prev.filter((p) => p.id !== id);
    });
  }, []);

  const clearPhotos = useCallback(() => {
    setPhotos((prev) => {
      prev.forEach((photo) => {
        FileSystem.deleteAsync(photo.uri, { idempotent: true }).catch(() => {});
      });
      return [];
    });
  }, []);

  const getPhotosBase64 = useCallback(async (): Promise<{ photos: { uri: string; base64: string }[]; skipped: number }> => {
    if (photos.length === 0) return { photos: [], skipped: 0 };

    const photosToRead = [...photos];
    setPhotos([]);

    // ~4 MB base64 ≈ ~3 MB raw image — reasonable limit per photo
    const MAX_BASE64_LENGTH = 4 * 1024 * 1024;
    const results: { uri: string; base64: string }[] = [];
    let skipped = 0;
    for (const photo of photosToRead) {
      try {
        const base64 = await FileSystem.readAsStringAsync(photo.uri, {
          encoding: FileSystem.EncodingType.Base64,
        });
        if (base64.length > MAX_BASE64_LENGTH) {
          console.warn(`Photo ${photo.id} exceeds max size (${(base64.length / 1024 / 1024).toFixed(1)} MB), skipping`);
          skipped++;
          continue;
        }
        results.push({ uri: photo.uri, base64 });
      } catch {
        skipped++;
      }
    }

    // Clean up temp files
    for (const photo of photosToRead) {
      FileSystem.deleteAsync(photo.uri, { idempotent: true }).catch(() => {});
    }

    return { photos: results, skipped };
  }, [photos]);

  const commitPhotos = useCallback(() => {
    if (photos.length === 0) return;

    const photosToProcess = [...photos];
    setPhotos([]);
    setBackgroundProcessing({
      isActive: true,
      totalPhotos: photosToProcess.length,
      completedPhotos: 0,
      totalItemsAdded: 0,
      failedPhotos: 0,
      status: 'processing',
    });

    // Background processing loop
    (async () => {
      let totalItemsAdded = 0;
      let failedPhotos = 0;

      for (let i = 0; i < photosToProcess.length; i++) {
        const photo = photosToProcess[i];

        for (let attempt = 0; attempt < 2; attempt++) {
          try {
            const base64 = await FileSystem.readAsStringAsync(photo.uri, {
              encoding: FileSystem.EncodingType.Base64,
            });
            const result = await analyzeAndAddItems(base64);
            totalItemsAdded += result.count;
            options?.onItemsAdded?.(result.items);
            break;
          } catch {
            if (attempt === 1) {
              failedPhotos++;
            }
          }
        }

        setBackgroundProcessing((prev) => ({
          ...prev,
          completedPhotos: i + 1,
          totalItemsAdded,
          failedPhotos,
        }));
      }

      // Clean up temp files
      for (const photo of photosToProcess) {
        FileSystem.deleteAsync(photo.uri, { idempotent: true }).catch(() => {});
      }

      // Log daily snap (fire-and-forget — don't block on failure)
      if (totalItemsAdded > 0) {
        logDailySnap().catch(() => {});
      }

      setBackgroundProcessing((prev) => ({
        ...prev,
        status: failedPhotos > 0 ? 'partial_failure' : 'success',
      }));
    })();
  }, [photos]);

  const dismissPill = useCallback(() => {
    setBackgroundProcessing({
      isActive: false,
      totalPhotos: 0,
      completedPhotos: 0,
      totalItemsAdded: 0,
      failedPhotos: 0,
      status: 'processing',
    });
  }, []);

  return {
    photos,
    canCapture,
    addPhoto,
    removePhoto,
    commitPhotos,
    getPhotosBase64,
    clearPhotos,
    backgroundProcessing,
    dismissPill,
  };
}
