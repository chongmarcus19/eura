/**
 * LiveKit Hook for Mira AI Agent
 * Manages LiveKit room connection and media tracks using React Native components
 */

import { useState, useCallback, useEffect } from 'react';
import { Room, RoomEvent, Track, ConnectionState, VideoPresets } from 'livekit-client';
import type { RemoteParticipant, LocalParticipant, RemoteTrackPublication, Participant } from 'livekit-client';
import { getLiveKitToken, LIVEKIT_URL } from '../services/livekit';

export type ConnectionStatus = 'disconnected' | 'connecting' | 'connected' | 'error';
export type AgentState = 'idle' | 'listening' | 'thinking' | 'speaking';

interface UseLiveKitReturn {
  // Connection state
  connectionStatus: ConnectionStatus;
  error: string | null;
  
  // Room and participants
  room: Room | null;
  localParticipant: LocalParticipant | null;
  remoteParticipants: RemoteParticipant[];
  
  // Agent state
  agentState: AgentState;
  agentTranscript: string;
  userTranscript: string;
  
  // Media controls
  isVideoEnabled: boolean;
  isAudioEnabled: boolean;
  toggleVideo: () => Promise<void>;
  toggleAudio: () => Promise<void>;
  
  // Connection controls
  connect: () => Promise<void>;
  disconnect: () => Promise<void>;
  
  // Audio level for visualization
  audioLevel: number;
}

export function useLiveKit(): UseLiveKitReturn {
  const [room, setRoom] = useState<Room | null>(null);
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>('disconnected');
  const [error, setError] = useState<string | null>(null);
  const [localParticipant, setLocalParticipant] = useState<LocalParticipant | null>(null);
  const [remoteParticipants, setRemoteParticipants] = useState<RemoteParticipant[]>([]);
  
  const [agentState, setAgentState] = useState<AgentState>('idle');
  const [agentTranscript, setAgentTranscript] = useState('');
  const [userTranscript, setUserTranscript] = useState('');
  
  const [isVideoEnabled, setIsVideoEnabled] = useState(true);
  const [isAudioEnabled, setIsAudioEnabled] = useState(true);
  const [audioLevel, setAudioLevel] = useState(0);

  // Clean up on unmount
  useEffect(() => {
    return () => {
      if (room) {
        room.disconnect();
      }
    };
  }, [room]);

  const connect = useCallback(async () => {
    try {
      setConnectionStatus('connecting');
      setError(null);

      // Get token from backend
      const { token } = await getLiveKitToken();

      // Create room
      const newRoom = new Room({
        adaptiveStream: true,
        dynacast: true,
        videoCaptureDefaults: {
          resolution: VideoPresets.h720.resolution,
        },
        audioCaptureDefaults: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      // Set up event listeners
      newRoom.on(RoomEvent.Connected, () => {
        console.log('Connected to LiveKit room');
        setConnectionStatus('connected');
        setLocalParticipant(newRoom.localParticipant);
      });

      newRoom.on(RoomEvent.Disconnected, () => {
        console.log('Disconnected from LiveKit room');
        setConnectionStatus('disconnected');
        setLocalParticipant(null);
        setRemoteParticipants([]);
        setAgentState('idle');
      });

      newRoom.on(RoomEvent.ParticipantConnected, (participant: RemoteParticipant) => {
        console.log('Participant connected:', participant.identity);
        setRemoteParticipants((prev) => [...prev, participant]);
        
        // Check if this is the AI agent
        if (participant.identity.startsWith('agent-')) {
          setAgentState('idle');
        }
      });

      newRoom.on(RoomEvent.ParticipantDisconnected, (participant: RemoteParticipant) => {
        console.log('Participant disconnected:', participant.identity);
        setRemoteParticipants((prev) => 
          prev.filter((p) => p.identity !== participant.identity)
        );
      });

      newRoom.on(RoomEvent.TrackSubscribed, (track: Track, publication: RemoteTrackPublication, participant: RemoteParticipant) => {
        console.log('Track subscribed:', track.kind, 'from', participant.identity);
        
        // Handle agent audio track for speaking state
        if (participant.identity.startsWith('agent-') && track.kind === Track.Kind.Audio) {
          setAgentState('speaking');
        }
      });

      newRoom.on(RoomEvent.TrackUnsubscribed, (track: Track, publication: RemoteTrackPublication, participant: RemoteParticipant) => {
        console.log('Track unsubscribed:', track.kind, 'from', participant.identity);
        
        if (participant.identity.startsWith('agent-') && track.kind === Track.Kind.Audio) {
          setAgentState('idle');
        }
      });

      newRoom.on(RoomEvent.ActiveSpeakersChanged, (speakers: Participant[]) => {
        // Update audio level based on active speakers
        if (speakers.length > 0) {
          const maxLevel = Math.max(...speakers.map((s) => s.audioLevel || 0));
          setAudioLevel(maxLevel);
        } else {
          setAudioLevel(0);
        }
      });

      newRoom.on(RoomEvent.DataReceived, (payload: Uint8Array, participant?: RemoteParticipant) => {
        try {
          const data = JSON.parse(new TextDecoder().decode(payload));
          
          // Handle different data types from the agent
          if (data.type === 'transcript') {
            if (data.role === 'agent') {
              setAgentTranscript(data.text);
            } else if (data.role === 'user') {
              setUserTranscript(data.text);
            }
          } else if (data.type === 'agent_state') {
            setAgentState(data.state as AgentState);
          }
        } catch (e) {
          console.error('Error parsing data:', e);
        }
      });

      newRoom.on(RoomEvent.ConnectionStateChanged, (state: ConnectionState) => {
        console.log('Connection state changed:', state);
        if (state === ConnectionState.Reconnecting) {
          setConnectionStatus('connecting');
        }
      });

      // Connect to room
      await newRoom.connect(LIVEKIT_URL, token);
      setRoom(newRoom);

      // Enable camera and microphone
      await newRoom.localParticipant.setCameraEnabled(true);
      await newRoom.localParticipant.setMicrophoneEnabled(true);

    } catch (err: any) {
      console.error('Error connecting to LiveKit:', err);
      setError(err.message || 'Failed to connect to Mira');
      setConnectionStatus('error');
    }
  }, []);

  const disconnect = useCallback(async () => {
    if (room) {
      await room.disconnect();
      setRoom(null);
    }
    setConnectionStatus('disconnected');
    setAgentState('idle');
    setAgentTranscript('');
    setUserTranscript('');
  }, [room]);

  const toggleVideo = useCallback(async () => {
    if (room?.localParticipant) {
      const newEnabled = !isVideoEnabled;
      await room.localParticipant.setCameraEnabled(newEnabled);
      setIsVideoEnabled(newEnabled);
    }
  }, [room, isVideoEnabled]);

  const toggleAudio = useCallback(async () => {
    if (room?.localParticipant) {
      const newEnabled = !isAudioEnabled;
      await room.localParticipant.setMicrophoneEnabled(newEnabled);
      setIsAudioEnabled(newEnabled);
    }
  }, [room, isAudioEnabled]);

  return {
    connectionStatus,
    error,
    room,
    localParticipant,
    remoteParticipants,
    agentState,
    agentTranscript,
    userTranscript,
    isVideoEnabled,
    isAudioEnabled,
    toggleVideo,
    toggleAudio,
    connect,
    disconnect,
    audioLevel,
  };
}
