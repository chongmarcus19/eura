/**
 * Conversation Service
 * Handles all text-mode chat operations
 */

import { http } from './client';
import type {
  Conversation,
  PaginatedResponse,
  StartConversationRequest,
  StartConversationResponse,
  SendMessageRequest,
  SendMessageResponse,
} from './types';

export async function startConversation(
  request?: StartConversationRequest,
): Promise<StartConversationResponse> {
  return http.post<StartConversationResponse>('/conversation/start', request || {});
}

export async function sendMessage(
  conversationId: string,
  request: SendMessageRequest,
): Promise<SendMessageResponse> {
  return http.post<SendMessageResponse>(
    `/conversation/${conversationId}/message`,
    request,
  );
}

export async function getConversation(conversationId: string): Promise<Conversation> {
  return http.get<Conversation>(`/conversation/${conversationId}`);
}

export async function getConversationHistory(
  page: number = 1,
  limit: number = 20,
): Promise<{ data: Conversation[]; pagination: PaginatedResponse<Conversation>['pagination'] }> {
  return http.get<{ data: Conversation[]; pagination: PaginatedResponse<Conversation>['pagination'] }>('/conversation/history', { page, limit });
}

export async function deleteConversation(conversationId: string): Promise<void> {
  return http.delete<void>(`/conversation/${conversationId}`);
}

export const conversationService = {
  startConversation,
  sendMessage,
  getConversation,
  getConversationHistory,
  deleteConversation,
};

export default conversationService;
