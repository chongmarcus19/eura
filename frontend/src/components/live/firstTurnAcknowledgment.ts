import type { AgentState, ConnectionStatus } from "../../hooks/useHumeEVI";

export const FIRST_TURN_ACK_DELAY_MS = 1_800;

export interface FirstTurnAcknowledgmentGate {
  firstRealTurn: boolean;
  agentState: AgentState;
  connectionStatus: ConnectionStatus;
  liveVoiceScreen: boolean;
  audioSuppressed: boolean;
  assistantTextArrived: boolean;
  assistantAudioArrived: boolean;
  alreadyPlayed: boolean;
  userInterrupted: boolean;
}

/** Pure gate only. Playback remains unowned until copy and physical-device AEC pass. */
export function canPlayFirstTurnAcknowledgment(gate: FirstTurnAcknowledgmentGate): boolean {
  return (
    gate.firstRealTurn &&
    gate.agentState === "thinking" &&
    gate.connectionStatus === "connected" &&
    gate.liveVoiceScreen &&
    !gate.audioSuppressed &&
    !gate.assistantTextArrived &&
    !gate.assistantAudioArrived &&
    !gate.alreadyPlayed &&
    !gate.userInterrupted
  );
}
