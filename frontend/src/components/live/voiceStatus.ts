type ConnectionStatus = "disconnected" | "connecting" | "connected" | "error";
type AgentState = "idle" | "listening" | "thinking" | "speaking";

interface VoiceStatusInput {
  connectionStatus: ConnectionStatus;
  agentState: AgentState;
  isSessionActive: boolean;
  isShowingEura: boolean;
  isVoiceSuspended: boolean;
  isAudioEnabled: boolean;
  isOutfitLoading: boolean;
  hasShopPending: boolean;
  hasThinkingAck: boolean;
  idlePrompt: string;
}

export interface VoiceStatus {
  text: string;
  isProcessing: boolean;
}

/**
 * Describe what Eura is doing, including work that outlives Hume's audio turn.
 *
 * `listening` is deliberately the lowest active priority: Hume returns to that state after a
 * commerce bridge line even though the sidecar search is still running. Calling that "listening"
 * makes a working app look stuck and invites the user to repeat the request.
 */
export function getVoiceStatus({
  connectionStatus,
  agentState,
  isSessionActive,
  isShowingEura,
  isVoiceSuspended,
  isAudioEnabled,
  isOutfitLoading,
  hasShopPending,
  hasThinkingAck,
  idlePrompt,
}: VoiceStatusInput): VoiceStatus {
  const isProcessing =
    connectionStatus === "connecting" ||
    isShowingEura ||
    agentState === "thinking" ||
    hasThinkingAck ||
    isOutfitLoading ||
    hasShopPending;

  if (isShowingEura) return { text: "Eura's looking...", isProcessing };
  if (connectionStatus === "error") {
    return { text: "Tap the orb to try again", isProcessing };
  }
  if (connectionStatus === "disconnected" && !isSessionActive) {
    return { text: idlePrompt, isProcessing };
  }
  if (connectionStatus === "connecting") {
    return { text: "Eura is getting ready...", isProcessing };
  }
  if (isVoiceSuspended && !isAudioEnabled) {
    return { text: "Mic off — unmute and she picks up where you left off", isProcessing };
  }
  if (isOutfitLoading) return { text: "Putting your outfit together...", isProcessing };
  if (hasShopPending) return { text: "Finding a few options...", isProcessing };
  if (hasThinkingAck) return { text: "Eura is thinking...", isProcessing };
  if (agentState === "thinking") return { text: "Eura is thinking...", isProcessing };
  if (agentState === "listening") return { text: "Listening...", isProcessing };
  if (agentState === "speaking") return { text: "", isProcessing };
  return { text: "Tap the orb to end", isProcessing };
}
