export type MicrophoneMode = "N/A" | "Standard" | "Voice Isolation" | "Wide Spectrum";

export type AudioModuleEvents = {
  onAudioInput: (params: AudioEventPayload) => void;
  onAudioOutputLevel: (params: AudioOutputLevelPayload) => void;
  onAudioSessionEvent: (params: AudioSessionEventPayload) => void;
  onError: (params: { message: string }) => void;
};

export type AudioEventPayload = {
  base64EncodedAudio: string;
};

export type AudioOutputLevelPayload = {
  decibels: number;
};

export type AudioSessionEventPayload = {
  kind: "interruption" | "route_change" | "media_services_reset" | "engine_configuration";
  phase?: "began" | "ended";
  reason?: number;
};
