/**
 * Bridge Service
 * Handles post-onboarding bridge API calls and pre-generation cache.
 */

import { http } from './client';

const BRIDGE_API = '/bridge';

// --- Types ---

export interface ColorPalette {
  season: string;
  undertone: string;
  best_colors: string[];
  avoid_colors: string[];
  depth?: string;
  chroma?: string;
}

export interface BridgeOutfitItem {
  id: string;
  category: string;
  color: string;
  name: string;
  style: string;
  imageUrl: string | null;
  role: 'seed' | 'suggested';
  layer_position: string;
}

export interface BridgeOutfitResponse {
  outfit_id: string;
  items: BridgeOutfitItem[];
  matchScore: number;
  reasoning: string;
  strengths: string[];
  improvements: string[];
}

export interface BridgeSwapResponse {
  swappedItem: {
    id: string;
    category: string;
    color: string;
    name: string;
    imageUrl: string | null;
  };
  updatedOutfit: {
    items: BridgeOutfitItem[];
  };
  comment: string;
}

// --- Pre-generation cache (module-level, outside React) ---
// OnboardingScreen sets this; bridge hook consumes it once on mount.
// Not in React state or nav params — Promises aren't serializable.
let _preGenPromise: Promise<BridgeOutfitResponse> | null = null;

export function setPreGeneratedOutfit(promise: Promise<BridgeOutfitResponse>) {
  _preGenPromise = promise;
}

export function consumePreGeneratedOutfit(): Promise<BridgeOutfitResponse> | null {
  const p = _preGenPromise;
  _preGenPromise = null; // Consume-once — prevents stale promises
  return p;
}

// --- API functions ---

export async function generateBridgeOutfit(params: {
  color_palette: ColorPalette;
  gender: string;
  aesthetic_picks: string[];
  occasion?: string;
  pinterest_keywords?: string[];
}): Promise<BridgeOutfitResponse> {
  return http.post<BridgeOutfitResponse>(`${BRIDGE_API}/generate-outfit`, params);
}

export async function swapBridgeItem(params: {
  current_outfit_item_ids: string[];
  swap_out_item_id: string;
  color_palette: ColorPalette;
  gender: string;
  aesthetic_picks: string[];
  occasion?: string;
}): Promise<BridgeSwapResponse> {
  return http.post<BridgeSwapResponse>(`${BRIDGE_API}/swap-item`, params);
}

// logBridgeInteraction — DEFERRED to post-TestFlight.
// TODO: Add POST /bridge/log-interaction when Taste Ledger pipeline
// supports bridge interaction signals. See Step 3 in plan.

export async function getColorPalette(): Promise<ColorPalette> {
  return http.get<ColorPalette>('/profile/color-palette');
}

/**
 * Synthesize TTS audio for bridge text using Eura's voice (OpenAI nova).
 * Returns an audio URL that can be played via expo-av.
 */
export async function synthesizeBridgeTTS(text: string): Promise<string> {
  const { API_BASE_URL } = require('./config');
  const { getAccessToken } = require('./client');

  const response = await fetch(`${API_BASE_URL}${BRIDGE_API}/tts`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${getAccessToken()}`,
    },
    body: JSON.stringify({ text }),
  });

  if (!response.ok) {
    throw new Error(`TTS request failed: ${response.status}`);
  }

  // Convert response to blob URL for expo-av playback
  const blob = await response.blob();
  const reader = new FileReader();
  return new Promise((resolve, reject) => {
    reader.onloadend = () => resolve(reader.result as string);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

/**
 * Generate a mannequin visualization (collage) of the current bridge outfit.
 * Returns base64 image string.
 */
export async function visualizeBridgeOutfit(params: {
  itemIds: string[];
  gender: string;
}): Promise<{ image: string }> {
  return http.post<{ image: string }>(`${BRIDGE_API}/visualize`, params);
}

export const bridgeService = {
  generateBridgeOutfit,
  swapBridgeItem,
  getColorPalette,
  synthesizeBridgeTTS,
  visualizeBridgeOutfit,
  setPreGeneratedOutfit,
  consumePreGeneratedOutfit,
};

export default bridgeService;
