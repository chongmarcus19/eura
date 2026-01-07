import { http } from './client';

export interface StyleSummary {
  pinterestPins: number;
  pinterestConfidence: number;
  savedOutfits: number;
  closetItems: number;
  likedOutfits: number;
  stylePreferences: string[];
  colorPreferences: string[];
  summary: string;
}

export interface UserStats {
  totalItems: number;
  totalOutfits: number;
  favoriteItems: number;
}

/**
 * Get comprehensive style summary combining all data sources
 */
export const getStyleSummary = async (): Promise<StyleSummary> => {
  return await http.get<StyleSummary>('/user/style-summary');
};

/**
 * Get user statistics (items, outfits, favorites)
 */
export const getUserStats = async (): Promise<UserStats> => {
  return await http.get<UserStats>('/user/stats');
};
