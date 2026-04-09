/**
 * useHumeEVI — Voice connection hook (replaces useLiveKit for voice)
 *
 * Manages the Hume EVI WebSocket connection for STT/TTS.
 * Audio is handled by the native Audio module (modules/audio).
 *
 * This hook ONLY handles voice. Structured data (outfits, auto-capture)
 * flows through useEuraSidecar.
 */

import { useState, useCallback, useEffect, useRef } from 'react';
import { AppState, AppStateStatus } from 'react-native';
import { HumeClient, type Hume } from 'hume';
import NativeAudio, { type AudioEventPayload } from '../../modules/audio';
import { ensureValidToken } from '../services/api/auth.service';
import { API_BASE_URL } from '../services/api/config';

export type ConnectionStatus = 'disconnected' | 'connecting' | 'connected' | 'error';
export type AgentState = 'idle' | 'listening' | 'thinking' | 'speaking';

// Hume config — in production, fetch access token from backend instead of using API key
const HUME_CONFIG_ID = process.env.EXPO_PUBLIC_HUME_CONFIG_ID || '';

interface UseHumeEVIReturn {
  connectionStatus: ConnectionStatus;
  error: string | null;

  agentState: AgentState;
  agentTranscript: string;
  userTranscript: string;

  isAudioEnabled: boolean;
  toggleAudio: () => void;

  connect: () => Promise<void>;
  disconnect: () => Promise<void>;

  // Emotion data from user's voice (bonus feature from Hume)
  userEmotions: Record<string, number> | null;

  // Session IDs for linking with sidecar
  chatId: string | null;
  chatGroupId: string | null;
}

export function useHumeEVI(): UseHumeEVIReturn {
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>('disconnected');
  const [error, setError] = useState<string | null>(null);
  const [agentState, setAgentState] = useState<AgentState>('idle');
  const [agentTranscript, setAgentTranscript] = useState('');
  const [userTranscript, setUserTranscript] = useState('');
  const [isAudioEnabled, setIsAudioEnabled] = useState(true);
  const [userEmotions, setUserEmotions] = useState<Record<string, number> | null>(null);
  const [chatId, setChatId] = useState<string | null>(null);
  const [chatGroupId, setChatGroupId] = useState<string | null>(null);

  const chatSocketRef = useRef<Hume.empathicVoice.chat.ChatSocket | null>(null);
  const isConnectingRef = useRef(false);

  const handleIncomingMessage = useCallback(async (message: Hume.empathicVoice.SubscribeEvent) => {
    switch (message.type) {
      case 'chat_metadata':
        setChatId(message.chat_id ?? null);
        setChatGroupId(message.chat_group_id ?? null);
        console.log(`[HumeEVI] Chat started: ${message.chat_id}`);
        break;

      case 'audio_output':
        setAgentState('speaking');
        if (message.data) await NativeAudio.enqueueAudio(message.data);
        break;

      case 'user_message':
        setAgentState('thinking');
        if (message.message?.content) {
          setUserTranscript(message.message.content);
        }
        // Extract emotion scores from prosody
        const prosody = (message as any).models?.prosody?.scores;
        if (prosody) {
          setUserEmotions(prosody);
        }
        break;

      case 'assistant_message':
        if (message.message?.content) {
          setAgentTranscript(message.message.content);
        }
        break;

      case 'user_interruption':
        NativeAudio.stopPlayback();
        break;

      case 'assistant_end':
        setAgentState('listening');
        break;

      case 'error':
        console.error('[HumeEVI] Error:', message);
        setError((message as any).message || 'Unknown EVI error');
        break;

      default:
        break;
    }
  }, []);

  const connect = useCallback(async () => {
    if (isConnectingRef.current || connectionStatus === 'connected') return;
    isConnectingRef.current = true;
    setConnectionStatus('connecting');
    setError(null);

    try {
      // Get mic permissions
      const hasPermission = await NativeAudio.getPermissions();
      if (!hasPermission) {
        throw new Error('Microphone permission denied');
      }

      // In production, fetch access token from our backend instead of using API key
      // For now, use API key directly (dev only)
      const hume = new HumeClient({
        apiKey: process.env.EXPO_PUBLIC_HUME_API_KEY || '',
      });

      const chatSocket = hume.empathicVoice.chat.connect({
        configId: HUME_CONFIG_ID,
      });

      chatSocket.on('open', async () => {
        console.log('[HumeEVI] Connected');
        setConnectionStatus('connected');

        // Start recording
        await NativeAudio.startRecording();

        // Configure audio format
        if (NativeAudio.isLinear16PCM) {
          chatSocket.sendSessionSettings({
            audio: {
              encoding: 'linear16',
              channels: 1,
              sampleRate: NativeAudio.sampleRate,
            },
          });
        }
      });

      chatSocket.on('message', handleIncomingMessage);

      chatSocket.on('error', (err: any) => {
        console.error('[HumeEVI] WebSocket error:', err);
        setError('Connection error');
        setConnectionStatus('error');
      });

      chatSocket.on('close', () => {
        console.log('[HumeEVI] Disconnected');
        setConnectionStatus('disconnected');
        setAgentState('idle');
      });

      chatSocketRef.current = chatSocket;

      // Stream mic audio to Hume
      NativeAudio.addListener('onAudioInput', ({ base64EncodedAudio }: AudioEventPayload) => {
        if (chatSocket.readyState === WebSocket.OPEN) {
          chatSocket.sendAudioInput({ data: base64EncodedAudio });
        }
      });

      NativeAudio.addListener('onError', ({ message }) => {
        console.error('[HumeEVI] Audio error:', message);
      });

    } catch (err: any) {
      console.error('[HumeEVI] Connect failed:', err);
      setError(err.message || 'Failed to connect');
      setConnectionStatus('error');
    } finally {
      isConnectingRef.current = false;
    }
  }, [connectionStatus, handleIncomingMessage]);

  const disconnect = useCallback(async () => {
    if (chatSocketRef.current) {
      chatSocketRef.current.close();
      chatSocketRef.current = null;
    }
    await NativeAudio.stopRecording().catch(() => {});
    await NativeAudio.stopPlayback().catch(() => {});
    setConnectionStatus('disconnected');
    setAgentState('idle');
    setChatId(null);
    setChatGroupId(null);
  }, []);

  const toggleAudio = useCallback(() => {
    const newState = !isAudioEnabled;
    setIsAudioEnabled(newState);
    if (newState) {
      NativeAudio.unmute();
    } else {
      NativeAudio.mute();
    }
  }, [isAudioEnabled]);

  // Handle app going to background
  useEffect(() => {
    const handleAppState = (nextState: AppStateStatus) => {
      if (nextState === 'background' && connectionStatus === 'connected') {
        disconnect();
      }
    };
    const sub = AppState.addEventListener('change', handleAppState);
    return () => sub.remove();
  }, [connectionStatus, disconnect]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      if (chatSocketRef.current) {
        chatSocketRef.current.close();
        chatSocketRef.current = null;
      }
      NativeAudio.stopRecording().catch(() => {});
      NativeAudio.stopPlayback().catch(() => {});
    };
  }, []);

  return {
    connectionStatus,
    error,
    agentState,
    agentTranscript,
    userTranscript,
    isAudioEnabled,
    toggleAudio,
    connect,
    disconnect,
    userEmotions,
    chatId,
    chatGroupId,
  };
}
