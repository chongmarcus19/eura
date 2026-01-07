/**
 * LiveKit Service for Mira AI Agent
 * Handles real-time video/audio communication with the AI fashion stylist
 */

import { API_BASE_URL } from '../api/config';
import { ensureValidToken } from '../api/auth.service';

export interface LiveKitTokenResponse {
  token: string;
  roomName: string;
  participantName: string;
  url: string;
}

/**
 * Get a LiveKit token for joining a room with the AI agent
 */
export async function getLiveKitToken(): Promise<LiveKitTokenResponse> {
  // Ensure we have a valid token, refresh if needed
  const accessToken = await ensureValidToken();
  
  if (!accessToken) {
    throw new Error('Not authenticated. Please log in again.');
  }
  
  const response = await fetch(`${API_BASE_URL}/livekit/token`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${accessToken}`,
    },
    body: JSON.stringify({
      roomName: `mira-session-${Date.now()}`,
    }),
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`Failed to get LiveKit token: ${errorText}`);
  }

  return response.json();
}
