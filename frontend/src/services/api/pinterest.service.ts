/**
 * Pinterest Integration Service — Milestone 1
 *
 * Handles Pinterest OAuth flow with persistent token storage:
 * - Connect (OAuth initiation)
 * - Board listing (with fashion confidence)
 * - Onboarding scan (async, 202)
 * - Status polling
 * - Taste profile fetching (source-agnostic /style/profile)
 * - Disconnect
 */

import { http } from './client';
import { Linking } from 'react-native';

// =============================================================================
// Types
// =============================================================================

/** Onboarding status (GET /pinterest/status) */
export interface PinterestStatus {
  has_pinterest_data: boolean;
  onboarding_status: 'pending' | 'scanning' | 'complete' | 'failed' | null;
  onboarding_completed: boolean;
  pins_scanned_count: number;
  mira_board_id: string | null;
  last_synced_at: string | null;
  failure_reason: 'insufficient_scopes' | 'board_deleted' | 'api_error' | null;
}

/** Board from GET /pinterest/boards */
export interface Board {
  id: string;
  name: string;
  pin_count: number;
  is_fashion: boolean;
  fashion_confidence: number;
  cover_image_url?: string | null;
}

/** Taste profile from GET /style/profile */
export interface TasteProfile {
  summary: string;
  colors: { name: string; count: number }[];
  vibes: { name: string; percentage: number }[];
  formality: { min: number; max: number; avg: number };
  stats: { closet_items: number; signal_count: number };
}

/** Style signal from GET /style/signals */
export interface StyleSignal {
  signal_id: string;
  source: string;
  pin_id?: string | null;
  attributes: Record<string, any>;
  thumbnail?: string; // base64 data URI
  created_at: string;
}

/** Connect response */
export interface PinterestConnectResponse {
  auth_url: string;
  state: string;
}

// =============================================================================
// Pinterest OAuth & Onboarding
// =============================================================================

/**
 * Get onboarding status (for polling).
 */
export async function getPinterestStatus(): Promise<PinterestStatus> {
  console.log('[Pinterest] Fetching status...');
  const response = await http.get<PinterestStatus>('/pinterest/status');
  console.log('[Pinterest] Status:', response);
  return response;
}

/**
 * Initiate Pinterest OAuth — returns auth URL.
 */
export async function connectPinterest(): Promise<PinterestConnectResponse> {
  console.log('[Pinterest] Initiating OAuth...');
  const response = await http.post<PinterestConnectResponse>('/pinterest/connect');
  console.log('[Pinterest] Auth URL received');
  return response;
}

/**
 * Open Pinterest auth URL in browser and wait for deep link callback.
 */
export async function startPinterestAuth(): Promise<void> {
  const { auth_url } = await connectPinterest();
  const canOpen = await Linking.canOpenURL(auth_url);
  if (!canOpen) {
    throw new Error('Cannot open Pinterest authorization URL');
  }
  await Linking.openURL(auth_url);
}

/**
 * Fetch boards with fashion confidence scores.
 * Requires a stored Pinterest connection (call after OAuth callback).
 */
export async function getBoards(): Promise<Board[]> {
  console.log('[Pinterest] Fetching boards...');
  const response = await http.get<{ boards: Board[] }>('/pinterest/boards');
  console.log('[Pinterest] Received', response.boards.length, 'boards');
  return response.boards;
}

/**
 * Start async onboarding scan (returns 202 immediately).
 * Frontend should poll getPinterestStatus() for completion.
 */
export async function startOnboarding(boardIds: string[]): Promise<void> {
  console.log('[Pinterest] Starting onboarding with', boardIds.length, 'boards');
  await http.post('/pinterest/onboard', { board_ids: boardIds });
  console.log('[Pinterest] Onboarding scan queued');
}

/**
 * Disconnect Pinterest — removes connection, board scans, pinterest signals.
 * Preserves upload signals.
 */
export async function disconnectPinterest(): Promise<{ success: boolean; message: string }> {
  console.log('[Pinterest] Disconnecting...');
  const response = await http.delete<{ success: boolean; message: string }>('/pinterest/disconnect');
  console.log('[Pinterest] Disconnect:', response.message);
  return response;
}

// =============================================================================
// Manual Sync (Milestone 2)
// =============================================================================

/**
 * Trigger manual sync of the Mira Style board (returns 202).
 * Frontend should poll getPinterestStatus() for completion.
 */
export async function triggerSync(): Promise<void> {
  console.log('[Pinterest] Triggering manual sync...');
  await http.post('/pinterest/sync');
  console.log('[Pinterest] Sync queued');
}

/**
 * Create the Mira Style board on Pinterest if it doesn't exist.
 * Returns immediately — board creation happens in background.
 */
export async function createMiraBoard(): Promise<{ message: string; mira_board_id?: string }> {
  console.log('[Pinterest] Creating Mira board...');
  const response = await http.post<{ message: string; mira_board_id?: string }>('/pinterest/create-board');
  console.log('[Pinterest] Board creation:', response.message);
  return response;
}

// =============================================================================
// Taste Profile (source-agnostic)
// =============================================================================

/**
 * Get the canonical taste profile (from ALL signals + closet).
 */
export async function getTasteProfile(): Promise<TasteProfile> {
  console.log('[Pinterest] Fetching taste profile...');
  // http.get auto-unwraps {success, data} → returns the TasteProfile directly
  const profile = await http.get<TasteProfile>('/style/profile');
  console.log('[Pinterest] Profile received');
  return profile;
}

// =============================================================================
// Style Signals
// =============================================================================

/**
 * Get all style signals for the user.
 */
export async function getStyleSignals(): Promise<{ signals: StyleSignal[]; count: number; cap: number }> {
  return await http.get('/style/signals');
}

/**
 * Delete a specific style signal.
 */
export async function deleteStyleSignal(signalId: string): Promise<void> {
  await http.delete(`/style/signals/${signalId}`);
}

// =============================================================================
// Deep Link Handler
// =============================================================================

/**
 * Handle Pinterest deep link callback.
 * Called when the app receives mira://pinterest-success or mira://pinterest-error.
 */
export function handlePinterestCallback(url: string): {
  success: boolean;
  message: string;
} {
  if (url.includes('pinterest-success')) {
    return { success: true, message: 'Pinterest connected successfully!' };
  } else if (url.includes('pinterest-error')) {
    const errorMatch = url.match(/error=([^&]+)/);
    const error = errorMatch ? decodeURIComponent(errorMatch[1]) : 'Unknown error';
    return { success: false, message: `Pinterest connection failed: ${error}` };
  }
  return { success: false, message: 'Invalid callback URL' };
}

// =============================================================================
// Legacy (kept for backward compatibility)
// =============================================================================

/** @deprecated Use startPinterestAuth() instead */
export const startPinterestSync = startPinterestAuth;

/** Legacy style DNA (from /pinterest/style-dna) */
export interface StyleDNA {
  userId: string;
  hasEmbedding: boolean;
  stylePreferences: Record<string, any>;
  colorPreferences: Record<string, any>;
  source: string;
  itemCount: number;
  clusterCount: number | null;
  confidence: number;
  lastSyncedAt: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

/** @deprecated Use getTasteProfile() instead */
export async function getStyleDNA(): Promise<StyleDNA> {
  return await http.get<StyleDNA>('/pinterest/style-dna');
}
