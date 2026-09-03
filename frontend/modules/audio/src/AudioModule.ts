import { NativeModule, requireNativeModule } from "expo";

import { AudioModuleEvents, MicrophoneMode } from "./AudioModule.types";

declare class AudioModule extends NativeModule<AudioModuleEvents> {
  readonly sampleRate: number;
  readonly isLinear16PCM: boolean;
  getPermissions(): Promise<boolean>;
  startRecording(): Promise<void>;
  stopRecording(): Promise<void>;
  restartRecording(): Promise<void>;
  enqueueAudio(base64EncodedAudio: string): Promise<void>;
  stopPlayback(): Promise<void>;
  interruptPlayback(): Promise<void>;
  mute(): Promise<void>;
  unmute(): Promise<void>;
  showMicrophoneModes(): Promise<void>;
  getMicrophoneMode(): Promise<MicrophoneMode>;
}

let _module: AudioModule | null = null;

function getAudioModule(): AudioModule {
  if (!_module) {
    _module = requireNativeModule<AudioModule>("Audio");
  }
  return _module;
}

export default new Proxy({} as AudioModule, {
  get(_, prop) {
    const mod = getAudioModule();
    const value = (mod as any)[prop];
    return typeof value === "function" ? value.bind(mod) : value;
  },
});
