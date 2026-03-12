/**
 * Bridge Service
 * Handles post-onboarding bridge API calls and pre-generation cache.
 */

import { http } from './client';
import * as FileSystem from 'expo-file-system/legacy';
import { API_BASE_URL } from './config';
import { getAccessToken } from './client';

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
 * Fetches MP3 audio, writes to temp file via expo-file-system, returns file URI.
 * FileReader is not available in React Native — we use base64 encoding instead.
 */
export async function synthesizeBridgeTTS(text: string): Promise<string> {
  const token = getAccessToken();
  if (!token) {
    throw new Error('TTS request failed: not authenticated');
  }

  const response = await fetch(`${API_BASE_URL}${BRIDGE_API}/tts`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ text }),
  });

  if (!response.ok) {
    throw new Error(`TTS request failed: ${response.status}`);
  }

  // Convert response to base64 via arraybuffer (RN-compatible, no FileReader)
  // Process in chunks to avoid O(n²) string concatenation
  const arrayBuffer = await response.arrayBuffer();
  const bytes = new Uint8Array(arrayBuffer);
  const CHUNK_SIZE = 8192;
  const chunks: string[] = [];
  for (let i = 0; i < bytes.length; i += CHUNK_SIZE) {
    const slice = bytes.subarray(i, Math.min(i + CHUNK_SIZE, bytes.length));
    chunks.push(String.fromCharCode(...slice));
  }
  const base64 = btoa(chunks.join(''));

  // Write to cache file for expo-av playback
  const filename = `bridge_tts_${Date.now()}.mp3`;
  const fileUri = `${FileSystem.cacheDirectory}${filename}`;
  await FileSystem.writeAsStringAsync(fileUri, base64, {
    encoding: FileSystem.EncodingType.Base64,
  });

  return fileUri;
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
