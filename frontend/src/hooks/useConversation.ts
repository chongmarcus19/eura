/**
 * useConversation — manages chat state for Text Mode
 */

import { useState, useCallback, useRef } from "react";
import { conversationService } from "../services/api/conversation.service";
import type { Message, MessageAttachment } from "../services/api/types";
import { readCachedLocation } from "./useEuraLocation";

interface UseConversationReturn {
  conversationId: string | null;
  messages: Message[];
  isLoading: boolean;
  isSending: boolean;
  error: string | null;
  startNewConversation: () => Promise<void>;
  loadConversation: (id: string) => Promise<void>;
  sendMessage: (content: string, attachments?: MessageAttachment[]) => Promise<void>;
  setError: (msg: string | null) => void;
  clearError: () => void;
}

export function useConversation(): UseConversationReturn {
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const conversationIdRef = useRef<string | null>(null);
  const startingRef = useRef(false);

  const startNewConversation = useCallback(async () => {
    if (startingRef.current) return; // Prevent race from rapid taps
    startingRef.current = true;
    // Clear stale state so sendMessage can't post into old conversation
    conversationIdRef.current = null;
    setConversationId(null);
    setMessages([]);
    setIsLoading(true);
    setError(null);
    try {
      // Cached coords (never prompts) → context.location so the backend resolves
      // weather/season ambient context for the text path. Read imperatively at start
      // time; omitted when there's no fresh cached fix (denied / not asked / stale).
      const loc = await readCachedLocation();
      const location = loc ? `${loc.latitude.toFixed(4)},${loc.longitude.toFixed(4)}` : null;
      const result = await conversationService.startConversation(
        location ? { context: { location } } : undefined,
      );
      const conv = result.conversation;
      conversationIdRef.current = conv.id;
      setConversationId(conv.id);
      // Deliberately not seeding a static greeting bubble from result.greeting
      // (board first-session-coaching #3/#8) — it added nothing and users
      // never asked for it. Only real prior messages are shown.
      setMessages(conv.messages?.length ? conv.messages : []);
    } catch (e: any) {
      setError(e.message || "Failed to start conversation");
    } finally {
      setIsLoading(false);
      startingRef.current = false;
    }
  }, []);

  const loadConversation = useCallback(async (id: string) => {
    setIsLoading(true);
    setError(null);
    try {
      const conv = await conversationService.getConversation(id);
      conversationIdRef.current = conv.id;
      setConversationId(conv.id);
      setMessages(conv.messages || []);
    } catch (e: any) {
      setError(e.message || "Failed to load conversation");
    } finally {
      setIsLoading(false);
    }
  }, []);

  const sendMessage = useCallback(async (content: string, attachments?: MessageAttachment[]) => {
    if (startingRef.current) {
      setError("Conversation is still starting — please wait");
      return;
    }
    const currentId = conversationIdRef.current;
    if (!currentId) {
      setError("No active conversation");
      return;
    }

    // Optimistic: add user message immediately
    const tempId = `temp-${Date.now()}`;
    const tempUserMsg: Message = {
      id: tempId,
      role: "user",
      content,
      timestamp: new Date().toISOString(),
      attachments: attachments || undefined,
    };
    setMessages((prev) => [...prev, tempUserMsg]);
    setIsSending(true);
    setError(null);

    try {
      const result = await conversationService.sendMessage(currentId, {
        content,
        attachments,
      });
      // Replace temp user message with real one, add assistant message(s)
      setMessages((prev) => {
        const withoutTemp = prev.filter((m) => m.id !== tempId);
        // Keep the optimistic user's key stable when server truth replaces its
        // fields. Remounting the same bubble under the server ID made it replay
        // its entrance motion before Eura's reply appeared.
        const stableUserMessage = { ...result.userMessage, id: tempId };
        const msgs = [stableUserMessage, result.assistantMessage];
        if (result.extraMessages) {
          msgs.push(...result.extraMessages);
        }
        return [...withoutTemp, ...msgs];
      });
    } catch (e: any) {
      setError(e.message || "Failed to send message");
      // Keep the user message visible so they know what failed
    } finally {
      setIsSending(false);
    }
  }, []);

  const clearError = useCallback(() => setError(null), []);

  return {
    conversationId,
    messages,
    isLoading,
    isSending,
    error,
    startNewConversation,
    loadConversation,
    sendMessage,
    setError,
    clearError,
  };
}
