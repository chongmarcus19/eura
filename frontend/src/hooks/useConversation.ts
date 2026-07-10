/**
 * useConversation — manages chat state for Text Mode
 */

import { useState, useCallback, useEffect, useRef } from "react";
import { conversationService } from "../services/api/conversation.service";
import type { Message, MessageAttachment } from "../services/api/types";
import { useEuraLocation } from "./useEuraLocation";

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

  // Location awareness — cached "lat,lon" (never prompts). Passed as context.location
  // on conversation start so the backend resolves weather/season ambient context for
  // the text path. Held in a ref so startNewConversation's identity stays stable; null
  // (no cache / permission denied) → omitted.
  const { location, asBackendString } = useEuraLocation();
  const locationStrRef = useRef<string | null>(null);
  useEffect(() => {
    locationStrRef.current = asBackendString();
  }, [location, asBackendString]);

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
      const loc = locationStrRef.current;
      const result = await conversationService.startConversation(
        loc ? { context: { location: loc } } : undefined,
      );
      const conv = result.conversation;
      conversationIdRef.current = conv.id;
      setConversationId(conv.id);
      // Start with greeting as first assistant message
      const greeting = result.greeting;
      const initialMessages: Message[] = conv.messages?.length
        ? conv.messages
        : greeting
          ? [
              {
                id: `greeting-${Date.now()}`,
                role: "assistant" as const,
                content: greeting,
                timestamp: new Date().toISOString(),
              },
            ]
          : [];
      setMessages(initialMessages);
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
        const msgs = [result.userMessage, result.assistantMessage];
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
