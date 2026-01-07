/**
 * LiveKit Service for Mira AI Agent
 * Handles real-time video/audio communication with the AI fashion stylist
 */

import { API_BASE_URL } from '../api/config';
import { getAccessToken } from '../api/client';

export interface LiveKitTokenResponse {
  token: string;
  roomName: string;
  participantName: string;
}

/**
 * Get a LiveKit token for joining a room with the AI agent
 */
export async function getLiveKitToken(): Promise<LiveKitTokenResponse> {
  const accessToken = getAccessToken();
  
  const response = await fetch(`${API_BASE_URL}/livekit/token`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': accessToken ? `Bearer ${accessToken}` : '',
    },
    body: JSON.stringify({
      roomName: `mira-session-${Date.now()}`,
    }),
  });

  if (!response.ok) {
    throw new Error('Failed to get LiveKit token');
  }

  return response.json();
}

/**
 * LiveKit WebSocket URL
 * Update this to your LiveKit server URL
 */
export const LIVEKIT_URL = __DEV__ 
  ? 'ws://localhost:7880' 
  : 'wss://your-livekit-server.com';
