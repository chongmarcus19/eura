export type MicrophoneMode = "N/A" | "Standard" | "Voice Isolation" | "Wide Spectrum";

export type AudioModuleEvents = {
  onAudioInput: (params: AudioEventPayload) => void;
  onAudioOutputLevel: (params: AudioOutputLevelPayload) => void;
  onError: (params: { message: string }) => void;
};

export type AudioEventPayload = {
  base64EncodedAudio: string;
};

export type AudioOutputLevelPayload = {
  decibels: number;
};
