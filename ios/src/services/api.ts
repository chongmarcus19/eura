import axios from 'axios';

// TODO: Replace with your actual backend URL
const API_BASE_URL = process.env.EXPO_PUBLIC_API_URL || 'http://localhost:8000';

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 10000,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Types
export interface OutfitAnalysis {
  rating: number;
  suggestions: string[];
  matchScore: number;
}

export interface StyleSuggestion {
  occasion: string;
  items: string[];
  description: string;
}

export interface ClosetItem {
  id: string;
  name: string;
  category: string;
  color: string;
  imageUrl?: string;
  tags: string[];
}

export interface Outfit {
  id: string;
  name: string;
  items: string[];
  occasion: string;
  date?: Date;
}

// Mock responses for development
const mockOutfitAnalysis: OutfitAnalysis = {
  rating: 8.5,
  suggestions: [
    'Your outfit looks great! The colors complement each other nicely.',
    'Consider adding a statement necklace to elevate the look.',
    'The fit is perfect for a casual day out.',
  ],
  matchScore: 0.85,
};

const mockStyleSuggestions: StyleSuggestion[] = [
  {
    occasion: 'Wedding',
    items: ['Midi Dress', 'Heels', 'Clutch'],
    description: 'A jewel-tone midi dress with elegant heels and a matching clutch.',
  },
  {
    occasion: 'Casual',
    items: ['White Tee', 'Blue Jeans', 'Blazer'],
    description: 'Casual chic with a white tee, blue jeans, and a structured blazer.',
  },
  {
    occasion: 'Professional',
    items: ['Black Pants', 'Blouse', 'Blazer'],
    description: 'Professional and polished with black pants and a classic blouse.',
  },
];

// API Functions

/**
 * Analyze an outfit from camera image
 * @param imageUri - URI of the captured image
 * @returns Outfit analysis with rating and suggestions
 */
export async function analyzeOutfit(imageUri: string): Promise<OutfitAnalysis> {
  try {
    // TODO: Implement actual API call
    // const formData = new FormData();
    // formData.append('image', { uri: imageUri, type: 'image/jpeg', name: 'outfit.jpg' });
    // const response = await api.post('/analyze-outfit', formData);
    // return response.data;
    
    // Mock delay
    await new Promise(resolve => setTimeout(resolve, 2000));
    return mockOutfitAnalysis;
  } catch (error) {
    console.error('Error analyzing outfit:', error);
    throw error;
  }
}

/**
 * Get style suggestions based on occasion
 * @param occasion - The occasion type (e.g., 'wedding', 'casual', 'professional')
 * @returns Array of style suggestions
 */
export async function getStyleSuggestions(occasion?: string): Promise<StyleSuggestion[]> {
  try {
    // TODO: Implement actual API call
    // const response = await api.get('/style-suggestions', { params: { occasion } });
    // return response.data;
    
    // Mock delay
    await new Promise(resolve => setTimeout(resolve, 1500));
    return mockStyleSuggestions;
  } catch (error) {
    console.error('Error getting style suggestions:', error);
    throw error;
  }
}

/**
 * Search closet items
 * @param query - Search query
 * @param filters - Optional filters (category, color, tags)
 * @returns Array of matching closet items
 */
export async function searchCloset(
  query: string,
  filters?: { category?: string; color?: string; tags?: string[] }
): Promise<ClosetItem[]> {
  try {
    // TODO: Implement actual API call
    // const response = await api.get('/closet/search', { params: { query, ...filters } });
    // return response.data;
    
    // Mock delay and data
    await new Promise(resolve => setTimeout(resolve, 1000));
    return [];
  } catch (error) {
    console.error('Error searching closet:', error);
    throw error;
  }
}

/**
 * Create a new outfit
 * @param outfit - Outfit data
 * @returns Created outfit with ID
 */
export async function createOutfit(outfit: Omit<Outfit, 'id'>): Promise<Outfit> {
  try {
    // TODO: Implement actual API call
    // const response = await api.post('/outfits', outfit);
    // return response.data;
    
    // Mock delay and data
    await new Promise(resolve => setTimeout(resolve, 1000));
    return {
      id: Math.random().toString(36).substr(2, 9),
      ...outfit,
    };
  } catch (error) {
    console.error('Error creating outfit:', error);
    throw error;
  }
}

/**
 * Get all saved outfits
 * @returns Array of saved outfits
 */
export async function getOutfits(): Promise<Outfit[]> {
  try {
    // TODO: Implement actual API call
    // const response = await api.get('/outfits');
    // return response.data;
    
    // Mock delay and data
    await new Promise(resolve => setTimeout(resolve, 1000));
    return [];
  } catch (error) {
    console.error('Error getting outfits:', error);
    throw error;
  }
}

/**
 * Get closet items
 * @returns Array of closet items
 */
export async function getClosetItems(): Promise<ClosetItem[]> {
  try {
    // TODO: Implement actual API call
    // const response = await api.get('/closet');
    // return response.data;
    
    // Mock delay and data
    await new Promise(resolve => setTimeout(resolve, 1000));
    return [];
  } catch (error) {
    console.error('Error getting closet items:', error);
    throw error;
  }
}

export default api;
