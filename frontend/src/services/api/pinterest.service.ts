/**
 * Pinterest Integration Service
 * 
 * Handles Pinterest OAuth flow and style DNA sync WITHOUT token storage.
 * Tokens are used once during OAuth callback and discarded.
 */

import { http } from './client';
import { Linking } from 'react-native';

/**
 * Pinterest sync status response
 */
export interface PinterestSyncStatus {
  has_pinterest_data: boolean;
  source: string | null;
  last_synced_at: string | null;
  item_count: number;
  confidence: number;
  style_dna_ready: boolean;
  is_syncing: boolean;  // True if background sync is in progress
}

/**
 * Style DNA response (from /pinterest/style-dna endpoint)
 */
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

/**
 * Pinterest connect response
 */
export interface PinterestConnectResponse {
  auth_url: string;
  state: string;
}

/**
 * Get Pinterest sync status from style DNA
 */
export async function getPinterestStatus(): Promise<PinterestSyncStatus> {
  console.log('[Pinterest] Fetching status...');
  const response = await http.get<PinterestSyncStatus>('/pinterest/status');
  console.log('[Pinterest] Status received:', response);
  return response;
}

/**
 * Initiate Pinterest OAuth flow (no token storage)
 * 
 * Opens Pinterest authorization URL in browser.
 * After user authorizes, Pinterest redirects to callback which:
 * 1. Exchanges code for token (one-time)
 * 2. Syncs pins immediately
 * 3. Discards token
 * 4. Redirects back to app via deep link
 * 
 * @returns Authorization URL and state token
 */
export async function connectPinterest(): Promise<PinterestConnectResponse> {
  console.log('[Pinterest] Initiating OAuth flow...');
  const response = await http.post<PinterestConnectResponse>('/pinterest/connect');
  console.log('[Pinterest] Auth URL received:', response.auth_url);
  return response;
}

/**
 * Open Pinterest authorization URL in browser
 * 
 * @param authUrl - Pinterest OAuth URL from backend
 */
async function openPinterestAuth(authUrl: string): Promise<void> {
  console.log('[Pinterest] Opening auth URL:', authUrl);
  const canOpen = await Linking.canOpenURL(authUrl);
  if (canOpen) {
    console.log('[Pinterest] Opening browser...');
    await Linking.openURL(authUrl);
  } else {
    console.error('[Pinterest] Cannot open URL:', authUrl);
    throw new Error('Cannot open Pinterest authorization URL');
  }
}

/**
 * Complete Pinterest connection flow
 * 
 * Call this from connectPinterest() to handle the full flow:
 * 1. Get auth URL
 * 2. Open in browser
 * 3. User authorizes on Pinterest
 * 4. Backend handles callback and syncs pins
 * 5. App receives deep link redirect
 */
export async function startPinterestSync(): Promise<void> {
  console.log('[Pinterest] Starting sync flow...');
  try {
    const { auth_url } = await connectPinterest();
    await openPinterestAuth(auth_url);
    console.log('[Pinterest] Auth flow initiated successfully');
  } catch (error) {
    console.error('[Pinterest] Error in startPinterestSync:', error);
    throw error;
  }
}

/**
 * Get user's style DNA (includes Pinterest data if synced)
 */
export async function getStyleDNA(): Promise<StyleDNA> {
  return await http.get<StyleDNA>('/pinterest/style-dna');
}

/**
 * Remove Pinterest data from style DNA
 * 
 * If source is 'pinterest', deletes the style DNA.
 * If source is 'merged', resets to defaults (loses closet data too).
 */
export async function disconnectPinterest(): Promise<{ success: boolean; message: string }> {
  console.log('[Pinterest] Disconnecting...');
  const response = await http.delete<{ success: boolean; message: string }>('/pinterest/disconnect');
  console.log('[Pinterest] Disconnect response:', response);
  return response;
}

/**
 * Handle Pinterest OAuth callback redirect
 * 
 * Call this when the app receives a deep link from Pinterest callback.
 * The backend handles the sync automatically, so this just confirms completion.
 * 
 * @param url - Deep link URL (e.g., mira://pinterest-success or mira://pinterest-error)
 * @returns Success status and message
 */
export function handlePinterestCallback(url: string): {
  success: boolean;
  message: string;
} {
  if (url.includes('pinterest-success')) {
    return {
      success: true,
      message: 'Pinterest sync completed successfully!',
    };
  } else if (url.includes('pinterest-error')) {
    // Extract error message from URL if available
    const errorMatch = url.match(/error=([^&]+)/);
    const error = errorMatch ? decodeURIComponent(errorMatch[1]) : 'Unknown error';
    return {
      success: false,
      message: `Pinterest sync failed: ${error}`,
    };
  }
  
  return {
    success: false,
    message: 'Invalid callback URL',
  };
}
