/**
 * LiveKit Hook for Mira AI Agent
 * Manages LiveKit room connection and media tracks using React Native components
 */

import { useState, useCallback, useEffect, useRef } from 'react';
import { registerGlobals, AudioSession } from '@livekit/react-native';
import { Room, RoomEvent, Track, ConnectionState, VideoPresets } from 'livekit-client';
import type { RemoteParticipant, LocalParticipant, RemoteTrackPublication, Participant } from 'livekit-client';
import { getLiveKitToken } from '../services/livekit';

// Register LiveKit globals for React Native
registerGlobals();

export type ConnectionStatus = 'disconnected' | 'connecting' | 'connected' | 'error';
export type AgentState = 'idle' | 'listening' | 'thinking' | 'speaking';

export interface OutfitItem {
  item_id: string;
  category: string;
  color: string;
  display_name: string;
  description: string;
  image: string; // base64 jpeg
}

export interface FitPreferenceOption {
  value: string;
  label: string;
  description: string;
}

export interface FitPreferencePrompt {
  options: FitPreferenceOption[];
}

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
  flipCamera: () => Promise<void>;
  isFrontCamera: boolean;

  // Connection controls
  connect: () => Promise<void>;
  disconnect: () => Promise<void>;
  
  // Audio level for visualization
  audioLevel: number;
  
  // Outfit preview
  currentOutfit: OutfitItem[] | null;
  isOutfitLoading: boolean;
  dismissOutfit: () => void;

  // Fit preference prompt
  fitPreferencePrompt: FitPreferencePrompt | null;
  dismissFitPreference: () => void;
}

export function useLiveKit(): UseLiveKitReturn {
  const [room, setRoom] = useState<Room | null>(null);
  const roomRef = useRef<Room | null>(null);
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
  const [isFrontCamera, setIsFrontCamera] = useState(true);
  
  // Outfit preview state
  const [currentOutfit, setCurrentOutfit] = useState<OutfitItem[] | null>(null);
  const [outfitBuffer, setOutfitBuffer] = useState<OutfitItem[]>([]);
  const [expectedItemCount, setExpectedItemCount] = useState(0);
  const [isOutfitLoading, setIsOutfitLoading] = useState(false);
  const outfitLoadingTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Fit preference prompt state
  const [fitPreferencePrompt, setFitPreferencePrompt] = useState<FitPreferencePrompt | null>(null);

  // Keep roomRef in sync with room state
  useEffect(() => {
    roomRef.current = room;
  }, [room]);

  // Clean up on unmount
  useEffect(() => {
    return () => {
      if (roomRef.current) {
        roomRef.current.removeAllListeners();
        roomRef.current.disconnect();
      }
      if (outfitLoadingTimeoutRef.current) {
        clearTimeout(outfitLoadingTimeoutRef.current);
        outfitLoadingTimeoutRef.current = null;
      }
      AudioSession.stopAudioSession();
    };
  }, []);

  const connect = useCallback(async () => {
    try {
      // Clean up any existing room and its listeners before creating a new one
      const currentRoom = roomRef.current;
      if (currentRoom) {
        currentRoom.removeAllListeners();
        await currentRoom.disconnect();
        setRoom(null);
      }

      setConnectionStatus('connecting');
      setError(null);

      // Configure and start iOS audio session (required for remote audio playback)
      await AudioSession.configureAudio({
        android: {
          preferredOutputList: ['speaker'],
        },
        ios: {
          defaultOutput: 'speaker',
        },
      });
      await AudioSession.startAudioSession();

      // Get token from backend
      const { token, url } = await getLiveKitToken();

      // Create room
      const newRoom = new Room({
        adaptiveStream: false, // Disable to maintain consistent resolution
        dynacast: true,
        videoCaptureDefaults: {
          resolution: VideoPresets.h1080.resolution,
        },
        publishDefaults: {
          videoEncoding: VideoPresets.h1080.encoding,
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
          } else if (data.type === 'outfit_header') {
            console.log(`[Outfit] Receiving ${data.total_items} items...`);
            setExpectedItemCount(data.total_items);
            setOutfitBuffer([]);
            setIsOutfitLoading(true);
            setCurrentOutfit(null); // Clear previous outfit — loading indicator shown separately

            // Auto-dismiss loading panel after 20s if no items arrive (prevents stuck state)
            if (outfitLoadingTimeoutRef.current) clearTimeout(outfitLoadingTimeoutRef.current);
            outfitLoadingTimeoutRef.current = setTimeout(() => {
              setIsOutfitLoading(false);
            }, 20000);
          } else if (data.type === 'fit_preference_prompt') {
            // Deferred fit preference collection — show tappable cards
            setFitPreferencePrompt({ options: data.options || [] });
          } else if (data.type === 'outfit_item') {
            // Add item to buffer
            const item: OutfitItem = {
              item_id: data.item_id,
              category: data.category,
              color: data.color,
              display_name: data.display_name,
              description: data.description,
              image: data.image,
            };
            
            setOutfitBuffer(prev => {
              const newBuffer = [...prev, item];
              console.log(`[Outfit] Received item ${data.index + 1}/${data.total}: ${item.display_name}`);
              
              // Check if we have all items
              if (newBuffer.length === data.total) {
                console.log('[Outfit] All items received, displaying outfit');
                setCurrentOutfit(newBuffer);
                setOutfitBuffer([]); // Clear buffer
                setExpectedItemCount(0);
                setIsOutfitLoading(false);
                if (outfitLoadingTimeoutRef.current) {
                  clearTimeout(outfitLoadingTimeoutRef.current);
                  outfitLoadingTimeoutRef.current = null;
                }
              }
              
              return newBuffer;
            });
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
      await newRoom.connect(url, token);
      setRoom(newRoom);

      // Enable camera and microphone based on pre-set state
      await newRoom.localParticipant.setCameraEnabled(isVideoEnabled);
      await newRoom.localParticipant.setMicrophoneEnabled(isAudioEnabled);

    } catch (err: any) {
      console.error('Error connecting to LiveKit:', err);
      setError(err.message || 'Failed to connect to Eura');
      setConnectionStatus('error');
    }
  }, [isVideoEnabled, isAudioEnabled]);

  const disconnect = useCallback(async () => {
    const currentRoom = roomRef.current;
    if (currentRoom) {
      currentRoom.removeAllListeners();
      await currentRoom.disconnect();
      setRoom(null);
    }
    if (outfitLoadingTimeoutRef.current) {
      clearTimeout(outfitLoadingTimeoutRef.current);
      outfitLoadingTimeoutRef.current = null;
    }
    await AudioSession.stopAudioSession();
    setConnectionStatus('disconnected');
    setAgentState('idle');
    setAgentTranscript('');
    setUserTranscript('');
    setIsOutfitLoading(false);
  }, []);

  const toggleVideo = useCallback(async () => {
    if (room?.localParticipant) {
      const newEnabled = !isVideoEnabled;
      await room.localParticipant.setCameraEnabled(newEnabled);
      setIsVideoEnabled(newEnabled);
    } else {
      // Pre-set state before connecting
      setIsVideoEnabled(prev => !prev);
    }
  }, [room, isVideoEnabled]);

  const toggleAudio = useCallback(async () => {
    if (room?.localParticipant) {
      const newEnabled = !isAudioEnabled;
      await room.localParticipant.setMicrophoneEnabled(newEnabled);
      setIsAudioEnabled(newEnabled);
    } else {
      // Pre-set state before connecting
      setIsAudioEnabled(prev => !prev);
    }
  }, [room, isAudioEnabled]);

  const flipCamera = useCallback(async () => {
    if (!room) {
      console.log('No room available for camera flip');
      return;
    }

    try {
      console.log('Starting camera flip...');
      
      // Get all available video devices using Room's built-in method
      const devices = await Room.getLocalDevices('videoinput');
      console.log(`Found ${devices.length} video devices:`, devices.map(d => ({ 
        id: d.deviceId, 
        label: d.label 
      })));
      
      // Determine target facing mode based on current state
      // On React Native, device labels typically contain "front" or "back"
      const targetFacing = isFrontCamera ? 'back' : 'front';
      console.log(`Looking for ${targetFacing} camera`);
      
      // Find the camera with the desired facing mode
      // React Native devices typically have labels like "Back Camera" or "Front Camera"
      let targetDevice = devices.find(device => 
        device.label.toLowerCase().includes(targetFacing)
      );
      
      // Fallback: try alternative naming patterns
      if (!targetDevice && targetFacing === 'back') {
        targetDevice = devices.find(device => 
          device.label.toLowerCase().includes('rear') ||
          device.label.toLowerCase().includes('environment')
        );
      }
      
      // Another fallback: use the other camera (assumes 2 cameras)
      if (!targetDevice && devices.length >= 2) {
        const currentDevice = await room.localParticipant
          .getTrackPublication(Track.Source.Camera)
          ?.videoTrack?.getDeviceId();
        targetDevice = devices.find(d => d.deviceId !== currentDevice);
        console.log('Using fallback: switching to other available camera');
      }
      
      if (!targetDevice) {
        console.warn('Target camera not found, available devices:', devices);
        return;
      }
      
      console.log('Switching to device:', targetDevice.label, targetDevice.deviceId);
      
      // Use Room's switchActiveDevice method (this is the proper LiveKit way)
      await room.switchActiveDevice('videoinput', targetDevice.deviceId);
      
      // Update our state to track which camera is active
      setIsFrontCamera(!isFrontCamera);
      console.log('Camera flipped successfully to:', targetFacing);
      
    } catch (err) {
      console.error('Error flipping camera:', err);
    }
  }, [room, isFrontCamera]);

  const dismissOutfit = useCallback(() => {
    console.log('[Outfit] Dismissing outfit preview');
    setCurrentOutfit(null);
    setOutfitBuffer([]);
    setExpectedItemCount(0);
    setIsOutfitLoading(false);
    if (outfitLoadingTimeoutRef.current) {
      clearTimeout(outfitLoadingTimeoutRef.current);
      outfitLoadingTimeoutRef.current = null;
    }
  }, []);

  const dismissFitPreference = useCallback(() => {
    setFitPreferencePrompt(null);
  }, []);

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
    flipCamera,
    isFrontCamera,
    connect,
    disconnect,
    audioLevel,
    currentOutfit,
    isOutfitLoading,
    dismissOutfit,
    fitPreferencePrompt,
    dismissFitPreference,
  };
}
