/**
 * =============================================================================
 * MIRA CONVERSATION API SERVICE
 * =============================================================================
 * 
 * Handles all Mira AI conversation-related API calls including:
 * - Starting and managing conversations
 * - Sending messages (text and voice)
 * - Receiving AI responses
 * - Voice transcription
 * - Text-to-speech synthesis
 * - Camera frame analysis
 * 
 * BACKEND ENDPOINTS REQUIRED:
 * - POST /api/conversations - Start new conversation
 * - GET /api/conversations/:id - Get conversation history
 * - POST /api/conversations/:id/messages - Send message
 * - GET /api/conversations - List past conversations
 * - DELETE /api/conversations/:id - Delete conversation
 * - POST /api/voice/transcribe - Transcribe audio
 * - POST /api/voice/synthesize - Text-to-speech
 * - POST /api/camera/analyze - Analyze camera frame
 * - POST /api/mira/quick-advice - Get quick styling advice
 * 
 * =============================================================================
 */

import { apiClient, createFormData } from './config';
import type {
  ApiResponse,
  PaginatedResponse,
  Conversation,
  ConversationMessage,
  StartConversationRequest,
  SendMessageRequest,
  MiraResponse,
  TranscribeVoiceRequest,
  TranscribeVoiceResponse,
  SynthesizeVoiceRequest,
  SynthesizeVoiceResponse,
  ConversationContext,
  WeatherInfo,
  Outfit,
  ClothingItem,
} from '../../types/api.types';

// =============================================================================
// CONVERSATION MANAGEMENT
// =============================================================================

/**
 * Start a new conversation with Mira
 * 
 * POST /api/conversations
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "initialMessage": "How does my outfit look?",  // Optional
 *   "context": {                                    // Optional
 *     "currentOutfit": "outfit-uuid",
 *     "currentItem": "item-uuid",
 *     "weather": {
 *       "temperature": 65,
 *       "condition": "sunny",
 *       "humidity": 45,
 *       "location": "New York, NY"
 *     },
 *     "upcomingEvent": "Work meeting",
 *     "mood": "confident",
 *     "cameraFrameUrl": "https://..."
 *   }
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "conversation-uuid",
 *     "userId": "user-uuid",
 *     "title": "Outfit Advice",
 *     "startedAt": "2024-11-15T10:30:00Z",
 *     "messages": [
 *       {
 *         "id": "msg-uuid",
 *         "role": "mira",
 *         "content": "Hi! I'm here to help you look amazing. What can I assist you with today?",
 *         "timestamp": "2024-11-15T10:30:00Z"
 *       }
 *     ],
 *     "context": { ... }
 *   }
 * }
 */
export const startConversation = async (
  request?: StartConversationRequest
): Promise<Conversation> => {
  const response = await apiClient.post<ApiResponse<Conversation>>(
    '/conversations',
    request || {}
  );
  return response.data.data;
};

/**
 * Get conversation by ID with full message history
 * 
 * GET /api/conversations/:id
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "conversation-uuid",
 *     "userId": "user-uuid",
 *     "title": "Outfit Advice",
 *     "startedAt": "2024-11-15T10:30:00Z",
 *     "endedAt": "2024-11-15T10:45:00Z",
 *     "messages": [
 *       {
 *         "id": "msg-1",
 *         "role": "mira",
 *         "content": "Hi! How can I help you today?",
 *         "timestamp": "2024-11-15T10:30:00Z"
 *       },
 *       {
 *         "id": "msg-2",
 *         "role": "user",
 *         "content": "What should I wear to a wedding?",
 *         "timestamp": "2024-11-15T10:30:30Z"
 *       },
 *       {
 *         "id": "msg-3",
 *         "role": "mira",
 *         "content": "I'd love to help! Let me suggest some options from your closet...",
 *         "timestamp": "2024-11-15T10:31:00Z",
 *         "suggestions": [
 *           {
 *             "type": "outfit",
 *             "outfitId": "outfit-uuid",
 *             "text": "This elegant dress with heels would be perfect!",
 *             "imageUrl": "https://..."
 *           }
 *         ],
 *         "actions": [
 *           {
 *             "label": "View Outfit",
 *             "action": "view_outfit",
 *             "payload": { "outfitId": "outfit-uuid" }
 *           }
 *         ]
 *       }
 *     ],
 *     "context": { ... },
 *     "relatedOutfits": [ ...Outfit[] ],
 *     "relatedItems": [ ...ClothingItem[] ]
 *   }
 * }
 */
export const getConversation = async (id: string): Promise<Conversation> => {
  const response = await apiClient.get<ApiResponse<Conversation>>(
    `/conversations/${id}`
  );
  return response.data.data;
};

/**
 * Send a message to Mira in an active conversation
 * 
 * POST /api/conversations/:id/messages
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "content": "What should I wear to a wedding?",
 *   "isVoice": false,                    // Optional: true if sent via voice
 *   "audioData": "base64-audio-data",    // Optional: for voice messages
 *   "cameraFrame": "base64-image-data"   // Optional: current camera frame
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "message": {
 *       "id": "msg-uuid",
 *       "role": "mira",
 *       "content": "For a wedding, I'd recommend...",
 *       "timestamp": "2024-11-15T10:31:00Z",
 *       "suggestions": [
 *         {
 *           "type": "outfit",
 *           "outfitId": "outfit-uuid",
 *           "text": "This elegant combination would be perfect!",
 *           "imageUrl": "https://cdn.mira.app/outfits/..."
 *         },
 *         {
 *           "type": "tip",
 *           "text": "Don't forget to consider the dress code - is it black tie or cocktail?"
 *         }
 *       ],
 *       "actions": [
 *         {
 *           "label": "Save Outfit",
 *           "action": "save_outfit",
 *           "payload": { "outfitId": "outfit-uuid" }
 *         },
 *         {
 *           "label": "Schedule for Event",
 *           "action": "schedule_outfit",
 *           "payload": { "outfitId": "outfit-uuid" }
 *         }
 *       ]
 *     },
 *     "audioUrl": "https://cdn.mira.app/audio/response.mp3",  // For TTS playback
 *     "shouldContinue": true  // Whether to keep listening
 *   }
 * }
 * 
 * Backend AI Processing Should:
 * 1. Understand user intent
 * 2. Consider user's closet items
 * 3. Consider user's style preferences
 * 4. Factor in any context (weather, event, etc.)
 * 5. Generate personalized suggestions
 * 6. Optionally generate outfit combinations
 * 7. Generate TTS audio if requested
 */
export const sendMessage = async (
  conversationId: string,
  message: SendMessageRequest
): Promise<MiraResponse> => {
  const response = await apiClient.post<ApiResponse<MiraResponse>>(
    `/conversations/${conversationId}/messages`,
    message
  );
  return response.data.data;
};

/**
 * End a conversation
 * 
 * PUT /api/conversations/:id/end
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "id": "conversation-uuid",
 *     "endedAt": "2024-11-15T10:45:00Z"
 *   }
 * }
 */
export const endConversation = async (
  id: string
): Promise<{ id: string; endedAt: string }> => {
  const response = await apiClient.put<ApiResponse<{ id: string; endedAt: string }>>(
    `/conversations/${id}/end`
  );
  return response.data.data;
};

/**
 * Get list of past conversations
 * 
 * GET /api/conversations
 * 
 * Query Parameters:
 * - page: number
 * - limit: number
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": [
 *     {
 *       "id": "uuid",
 *       "title": "Outfit Advice",
 *       "startedAt": "2024-11-15T10:30:00Z",
 *       "endedAt": "2024-11-15T10:45:00Z",
 *       "messageCount": 8,
 *       "lastMessage": "Thanks Mira, that was helpful!"
 *     }
 *   ],
 *   "pagination": { ... }
 * }
 */
export const getConversations = async (
  page: number = 1,
  limit: number = 20
): Promise<PaginatedResponse<Conversation>> => {
  const response = await apiClient.get<PaginatedResponse<Conversation>>(
    `/conversations?page=${page}&limit=${limit}`
  );
  return response.data;
};

/**
 * Delete a conversation
 * 
 * DELETE /api/conversations/:id
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": null,
 *   "message": "Conversation deleted"
 * }
 */
export const deleteConversation = async (id: string): Promise<void> => {
  await apiClient.delete(`/conversations/${id}`);
};

// =============================================================================
// VOICE PROCESSING
// =============================================================================

/**
 * Transcribe audio to text
 * 
 * POST /api/voice/transcribe
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * - Content-Type: multipart/form-data OR application/json
 * 
 * Request Body (JSON):
 * {
 *   "audioData": "base64-encoded-audio",
 *   "format": "webm" // or "wav", "mp3"
 * }
 * 
 * OR Request Body (multipart/form-data):
 * - audio: File
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "text": "What should I wear to a wedding?",
 *     "confidence": 0.95,
 *     "duration": 2.5  // Audio duration in seconds
 *   }
 * }
 * 
 * Backend Should:
 * - Use speech-to-text service (e.g., AWS Transcribe, Google Speech)
 * - Handle multiple audio formats
 * - Return confidence score
 */
export const transcribeAudio = async (
  audioData: string | File,
  format?: 'webm' | 'wav' | 'mp3'
): Promise<TranscribeVoiceResponse> => {
  let response;
  
  if (audioData instanceof File) {
    const formData = new FormData();
    formData.append('audio', audioData);
    response = await apiClient.post<ApiResponse<TranscribeVoiceResponse>>(
      '/voice/transcribe',
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' } }
    );
  } else {
    response = await apiClient.post<ApiResponse<TranscribeVoiceResponse>>(
      '/voice/transcribe',
      { audioData, format: format || 'webm' } as TranscribeVoiceRequest
    );
  }
  
  return response.data.data;
};

/**
 * Synthesize text to speech
 * 
 * POST /api/voice/synthesize
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "text": "I'd recommend your navy blazer with white pants!",
 *   "voice": "default" // or "warm", "professional"
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "audioUrl": "https://cdn.mira.app/audio/tts-uuid.mp3",
 *     "duration": 3.2  // Audio duration in seconds
 *   }
 * }
 * 
 * Backend Should:
 * - Use text-to-speech service (e.g., AWS Polly, Google TTS)
 * - Support multiple voice options
 * - Return audio URL for playback
 */
export const synthesizeVoice = async (
  text: string,
  voice: 'default' | 'warm' | 'professional' = 'default'
): Promise<SynthesizeVoiceResponse> => {
  const response = await apiClient.post<ApiResponse<SynthesizeVoiceResponse>>(
    '/voice/synthesize',
    { text, voice } as SynthesizeVoiceRequest
  );
  return response.data.data;
};

// =============================================================================
// CAMERA ANALYSIS
// =============================================================================

/**
 * Analyze camera frame for outfit feedback
 * 
 * POST /api/camera/analyze
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * - Content-Type: multipart/form-data OR application/json
 * 
 * Request Body (JSON):
 * {
 *   "imageData": "base64-encoded-image",
 *   "analysisType": "outfit" // or "item", "style"
 * }
 * 
 * OR Request Body (multipart/form-data):
 * - image: File
 * - analysisType: string
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "analysis": {
 *       "detectedItems": [
 *         {
 *           "type": "top",
 *           "color": "Blue",
 *           "pattern": "Solid",
 *           "confidence": 0.92
 *         },
 *         {
 *           "type": "bottom",
 *           "color": "Black",
 *           "pattern": "Solid",
 *           "confidence": 0.89
 *         }
 *       ],
 *       "overallStyle": "Business Casual",
 *       "colorHarmony": 85,
 *       "suggestions": [
 *         "Consider adding a belt to define your waist",
 *         "A watch would complement this look nicely"
 *       ]
 *     }
 *   }
 * }
 */
export const analyzeCameraFrame = async (
  imageData: string | File,
  analysisType: 'outfit' | 'item' | 'style' = 'outfit'
): Promise<{
  analysis: {
    detectedItems: Array<{
      type: string;
      color: string;
      pattern: string;
      confidence: number;
    }>;
    overallStyle?: string;
    colorHarmony?: number;
    suggestions: string[];
  };
}> => {
  let response;
  
  if (imageData instanceof File) {
    const formData = new FormData();
    formData.append('image', imageData);
    formData.append('analysisType', analysisType);
    response = await apiClient.post<ApiResponse<{
      analysis: {
        detectedItems: Array<{
          type: string;
          color: string;
          pattern: string;
          confidence: number;
        }>;
        overallStyle?: string;
        colorHarmony?: number;
        suggestions: string[];
      };
    }>>('/camera/analyze', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  } else {
    response = await apiClient.post<ApiResponse<{
      analysis: {
        detectedItems: Array<{
          type: string;
          color: string;
          pattern: string;
          confidence: number;
        }>;
        overallStyle?: string;
        colorHarmony?: number;
        suggestions: string[];
      };
    }>>('/camera/analyze', { imageData, analysisType });
  }
  
  return response.data.data;
};

// =============================================================================
// QUICK ADVICE (Stateless)
// =============================================================================

/**
 * Get quick styling advice without starting a full conversation
 * 
 * POST /api/mira/quick-advice
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "question": "What should I wear to a job interview?",
 *   "context": {
 *     "weather": { ... },
 *     "occasion": "Interview"
 *   }
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "advice": "For a job interview, I'd recommend...",
 *     "suggestedOutfits": [ ...Outfit[] ],
 *     "suggestedItems": [ ...ClothingItem[] ],
 *     "tips": [
 *       "Dress one level above the company's dress code",
 *       "Stick to neutral, professional colors"
 *     ]
 *   }
 * }
 */
export const getQuickAdvice = async (
  question: string,
  context?: Partial<ConversationContext>
): Promise<{
  advice: string;
  suggestedOutfits?: Outfit[];
  suggestedItems?: ClothingItem[];
  tips: string[];
}> => {
  const response = await apiClient.post<ApiResponse<{
    advice: string;
    suggestedOutfits?: Outfit[];
    suggestedItems?: ClothingItem[];
    tips: string[];
  }>>('/mira/quick-advice', { question, context });
  return response.data.data;
};

/**
 * Get weather-based outfit recommendation
 * 
 * POST /api/mira/weather-recommendation
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Request Body:
 * {
 *   "weather": {
 *     "temperature": 45,
 *     "condition": "rainy",
 *     "humidity": 80,
 *     "location": "Seattle, WA"
 *   },
 *   "occasion": "Work"  // Optional
 * }
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "recommendation": "It's chilly and rainy today. Here's what I suggest...",
 *     "outfit": { ...Outfit },
 *     "tips": [
 *       "Don't forget your umbrella!",
 *       "Waterproof boots would be ideal"
 *     ]
 *   }
 * }
 */
export const getWeatherRecommendation = async (
  weather: WeatherInfo,
  occasion?: string
): Promise<{
  recommendation: string;
  outfit?: Outfit;
  tips: string[];
}> => {
  const response = await apiClient.post<ApiResponse<{
    recommendation: string;
    outfit?: Outfit;
    tips: string[];
  }>>('/mira/weather-recommendation', { weather, occasion });
  return response.data.data;
};

/**
 * Get daily outfit suggestion
 * 
 * GET /api/mira/daily-suggestion
 * 
 * Query Parameters:
 * - date: string (ISO date, defaults to today)
 * 
 * Headers:
 * - Authorization: Bearer <accessToken>
 * 
 * Response:
 * {
 *   "success": true,
 *   "data": {
 *     "date": "2024-11-15",
 *     "greeting": "Good morning! Ready for a stylish day?",
 *     "outfit": { ...Outfit },
 *     "reason": "Based on your calendar and the weather forecast...",
 *     "alternatives": [ ...Outfit[] ]
 *   }
 * }
 */
export const getDailySuggestion = async (
  date?: string
): Promise<{
  date: string;
  greeting: string;
  outfit?: Outfit;
  reason: string;
  alternatives: Outfit[];
}> => {
  const queryParam = date ? `?date=${date}` : '';
  const response = await apiClient.get<ApiResponse<{
    date: string;
    greeting: string;
    outfit?: Outfit;
    reason: string;
    alternatives: Outfit[];
  }>>(`/mira/daily-suggestion${queryParam}`);
  return response.data.data;
};

// =============================================================================
// CONVERSATION SERVICE OBJECT
// =============================================================================

export const ConversationService = {
  // Conversation Management
  startConversation,
  getConversation,
  sendMessage,
  endConversation,
  getConversations,
  deleteConversation,
  
  // Voice Processing
  transcribeAudio,
  synthesizeVoice,
  
  // Camera Analysis
  analyzeCameraFrame,
  
  // Quick Advice
  getQuickAdvice,
  getWeatherRecommendation,
  getDailySuggestion,
};

export default ConversationService;
