/**
 * Photo Grading Service
 * Handles photo quality grading before closet addition
 */

import { http } from './client';

export interface PhotoGradeMetric {
  name: string;
  score: number | null;
  passed: boolean;
  message: string;
}

export interface PhotoGradeResponse {
  score: number;
  passed: boolean;
  metrics: Record<string, PhotoGradeMetric>;
  thumbnail: string;
}

/**
 * Grade a photo for quality (blur, lighting, resolution)
 */
export async function gradePhoto(imageBase64: string): Promise<PhotoGradeResponse> {
  return http.post<PhotoGradeResponse>('/api/v1/photo-grading/grade', { image: imageBase64 });
}

export const photoGradingService = {
  gradePhoto,
};

export default photoGradingService;
