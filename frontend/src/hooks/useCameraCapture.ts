import { useState, useCallback, useRef } from "react";
import * as FileSystem from "expo-file-system/legacy";
import { gradePhoto, PhotoGradeMetric } from "../services/api/photoGrading.service";

/** Resize image to max 1500px on longest side before upload (downscale only). */
async function resizeForUpload(uri: string): Promise<string> {
  try {
    // Dynamic import — expo-image-manipulator may not be installed
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    const mod = await (Function('return import("expo-image-manipulator")')() as Promise<any>);
    const { manipulateAsync, SaveFormat } = mod;

    // Read dimensions first to avoid upscaling small images
    const info = await manipulateAsync(uri, []);
    const { width, height } = info;
    const longestSide = Math.max(width, height);
    if (longestSide <= 1500) {
      // Already small enough — just compress
      const compressed = await manipulateAsync(uri, [], {
        compress: 0.85,
        format: SaveFormat.JPEG,
      });
      return compressed.uri;
    }

    // Resize based on longest side to preserve aspect ratio
    const resizeAction =
      width >= height ? { resize: { width: 1500 } } : { resize: { height: 1500 } };
    const result = await manipulateAsync(uri, [resizeAction], {
      compress: 0.85,
      format: SaveFormat.JPEG,
    });
    return result.uri;
  } catch {
    // expo-image-manipulator not available — return original URI
    return uri;
  }
}

const MAX_PHOTOS = 10;

export interface CapturedPhoto {
  id: string;
  captureId?: string; // Agent's capture_id for matching late-arriving original frames
  uri: string;
  originalUri?: string; // Original full frame (for closet pipeline when preview is a cutout)
  gradeScore: number | null;
  gradeLabel: string | null;
  gradeTier: "good" | "okay" | "poor" | null;
  isGrading: boolean;
  // Auto-mode pre-computed metadata (skip re-segmentation on ingest)
  embedding?: number[];
  autoCategory?: string;
}

function getGradeLabel(metrics: Record<string, PhotoGradeMetric>): string | null {
  const metricLabels: Record<string, string> = {
    blur: "Blurry",
    lighting: "Dim lighting",
    resolution: "Low resolution",
  };
  let worstKey = "";
  let worstScore = 100;
  for (const [key, val] of Object.entries(metrics)) {
    if (val.score !== null && val.score < worstScore) {
      worstScore = val.score;
      worstKey = key;
    }
  }
  if (worstScore >= 80) return null;
  return metricLabels[worstKey] || "Poor quality";
}

function getGradeTier(score: number): "good" | "okay" | "poor" {
  if (score >= 80) return "good";
  if (score >= 50) return "okay";
  return "poor";
}

export interface UseCameraCaptureReturn {
  photos: CapturedPhoto[];
  canCapture: boolean;
  remainingSlots: number;
  addPhoto: (uri: string, options?: { skipGrading?: boolean }) => void;
  addPhotoFromBase64: (
    base64Image: string,
    originalBase64?: string,
    captureId?: string,
    metadata?: { embedding?: number[]; category?: string },
  ) => void;
  updateOriginal: (captureId: string, originalBase64: string) => void;
  updateOriginalFromUri: (captureId: string, originalUri: string) => void;
  replacePhoto: (oldCaptureId: string, newBase64: string, newCaptureId: string) => void;
  removePhoto: (id: string) => void;
  getPhotosBase64: () => Promise<{ photos: { uri: string; base64: string }[]; skipped: number }>;
  clearPhotos: () => void;
}

export function useCameraCapture(): UseCameraCaptureReturn {
  const [photos, setPhotos] = useState<CapturedPhoto[]>([]);

  // Only count manual photos (no captureId) against the limit — auto-captured items are unlimited
  const manualPhotoCount = photos.filter((p) => !p.captureId).length;
  const canCapture = manualPhotoCount < MAX_PHOTOS;

  const addPhoto = useCallback((uri: string, options?: { skipGrading?: boolean }) => {
    const photoId = `photo-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const shouldGrade = !options?.skipGrading;

    const newPhoto: CapturedPhoto = {
      id: photoId,
      uri,
      gradeScore: null,
      gradeLabel: null,
      gradeTier: null,
      isGrading: shouldGrade,
    };

    setPhotos((prev) => [...prev, newPhoto]);

    (async () => {
      try {
        // Normalize to JPEG — gallery images may be HEIC which the backend can't decode.
        // Also caps resolution at 1500px so grading base64 payloads stay reasonable.
        const normalizedUri = await resizeForUpload(uri);
        if (normalizedUri !== uri) {
          setPhotos((prev) =>
            prev.map((p) => (p.id === photoId ? { ...p, uri: normalizedUri } : p)),
          );
        }

        if (!shouldGrade) return;

        const base64 = await FileSystem.readAsStringAsync(normalizedUri, {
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
              : p,
          ),
        );
      } catch {
        setPhotos((prev) => prev.map((p) => (p.id === photoId ? { ...p, isGrading: false } : p)));
      }
    })();
  }, []);

  const addPhotoFromBase64 = useCallback(
    (
      base64Image: string,
      originalBase64?: string,
      captureId?: string,
      metadata?: { embedding?: number[]; category?: string },
    ) => {
      // Save base64 to a temp file, then add as a normal photo with grading
      // Detect PNG (starts with iVBOR) vs JPEG for correct extension
      const isPng = base64Image.startsWith("iVBOR");
      const ext = isPng ? "png" : "jpg";
      const photoId = `auto-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const tempUri = `${FileSystem.cacheDirectory}${photoId}.${ext}`;

      (async () => {
        try {
          await FileSystem.writeAsStringAsync(tempUri, base64Image, {
            encoding: FileSystem.EncodingType.Base64,
          });

          // If original frame provided (auto-mode), save it separately for closet pipeline
          let originalUri: string | undefined;
          if (originalBase64) {
            originalUri = `${FileSystem.cacheDirectory}${photoId}-original.jpg`;
            await FileSystem.writeAsStringAsync(originalUri, originalBase64, {
              encoding: FileSystem.EncodingType.Base64,
            });
          }

          // Auto-captured items (have a captureId) skip grading — the agent
          // already quality-scored them and rapid gradePhoto calls overwhelm the API.
          const isAutoCaptured = !!captureId;
          const shouldGrade = !isPng && !isAutoCaptured;

          const newPhoto: CapturedPhoto = {
            id: photoId,
            captureId,
            uri: tempUri,
            originalUri,
            gradeScore: null,
            gradeLabel: null,
            gradeTier: null,
            isGrading: shouldGrade,
            embedding: metadata?.embedding,
            autoCategory: metadata?.category,
          };

          setPhotos((prev) => [...prev, newPhoto]);

          // Grade raw photos only — segmented cutouts and auto-captures skip grading
          if (shouldGrade) {
            try {
              const gradeResult = await gradePhoto(base64Image);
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
                    : p,
                ),
              );
            } catch {
              setPhotos((prev) =>
                prev.map((p) => (p.id === photoId ? { ...p, isGrading: false } : p)),
              );
            }
          }
        } catch (err) {
          console.warn("Failed to save auto-captured photo:", err);
        }
      })();
    },
    [],
  );

  // Update a photo's originalUri when the original frame arrives later
  const updatedOriginalsRef = useRef<Set<string>>(new Set());
  const updateOriginal = useCallback((captureId: string, originalBase64: string) => {
    if (updatedOriginalsRef.current.has(captureId)) return;
    updatedOriginalsRef.current.add(captureId);

    (async () => {
      try {
        const originalUri = `${FileSystem.cacheDirectory}${captureId}-original.jpg`;
        await FileSystem.writeAsStringAsync(originalUri, originalBase64, {
          encoding: FileSystem.EncodingType.Base64,
        });
        setPhotos((prev) =>
          prev.map((p) => (p.captureId === captureId ? { ...p, originalUri } : p)),
        );
        console.log(`[AddMode] Saved original for ${captureId}`);
      } catch (err) {
        console.warn("Failed to save original frame:", err);
      }
    })();
  }, []);

  // Update a photo's originalUri directly from a file URI (native snapshot — always overrides)
  const updateOriginalFromUri = useCallback((captureId: string, originalUri: string) => {
    updatedOriginalsRef.current.add(captureId);
    setPhotos((prev) => prev.map((p) => (p.captureId === captureId ? { ...p, originalUri } : p)));
    console.log(`[AddMode] Set native snapshot original for ${captureId}`);
  }, []);

  const replacePhoto = useCallback(
    (oldCaptureId: string, newBase64: string, newCaptureId: string) => {
      const isPng = newBase64.startsWith("iVBOR");
      const ext = isPng ? "png" : "jpg";
      const newPhotoId = `auto-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      const tempUri = `${FileSystem.cacheDirectory}${newPhotoId}.${ext}`;

      (async () => {
        try {
          await FileSystem.writeAsStringAsync(tempUri, newBase64, {
            encoding: FileSystem.EncodingType.Base64,
          });

          setPhotos((prev) => {
            const idx = prev.findIndex((p) => p.captureId === oldCaptureId);
            if (idx === -1) {
              console.warn(`[AddMode] replacePhoto: could not find captureId=${oldCaptureId}`);
              return prev;
            }
            const oldPhoto = prev[idx];
            // Delete old temp file
            FileSystem.deleteAsync(oldPhoto.uri, { idempotent: true }).catch(() => {});

            const updated = [...prev];
            updated[idx] = {
              ...oldPhoto,
              id: newPhotoId,
              captureId: newCaptureId,
              uri: tempUri,
              isGrading: false,
            };
            return updated;
          });
          console.log(`[AddMode] Replaced ${oldCaptureId} → ${newCaptureId}`);
        } catch (err) {
          console.warn("Failed to replace photo:", err);
        }
      })();
    },
    [],
  );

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

  const getPhotosBase64 = useCallback(async (): Promise<{
    photos: { uri: string; base64: string }[];
    skipped: number;
  }> => {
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
          console.warn(
            `Photo ${photo.id} exceeds max size (${(base64.length / 1024 / 1024).toFixed(1)} MB), skipping`,
          );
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

  return {
    photos,
    canCapture,
    remainingSlots: MAX_PHOTOS - manualPhotoCount,
    addPhoto,
    addPhotoFromBase64,
    updateOriginal,
    updateOriginalFromUri,
    replacePhoto,
    removePhoto,
    getPhotosBase64,
    clearPhotos,
  };
}
