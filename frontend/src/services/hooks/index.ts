/**
 * =============================================================================
 * MIRA HOOKS - INDEX
 * =============================================================================
 * 
 * Central export for all custom hooks
 * 
 * =============================================================================
 */

// API Hooks
export {
  // Auth
  useAuth,
  usePreferences,
  
  // Closet
  useClosetItems,
  useClosetItem,
  useClosetStats,
  useAddClosetItem,
  useUpdateClosetItem,
  useDeleteClosetItem,
  useToggleFavorite,
  useRecentItems,
  
  // Outfits
  useOutfits,
  useOutfit,
  useCreateOutfit,
  useUpdateOutfit,
  useDeleteOutfit,
  useGenerateOutfit,
  useGenerateRandomOutfit,
  useOutfitCalendar,
  useScheduleOutfit,
  useFavoriteOutfits,
  
  // Conversations
  useConversation,
  useVoiceTranscription,
  useTextToSpeech,
  useQuickAdvice,
  useDailySuggestion,
  
  // Images
  useImageUpload,
  useImageAnalysis,
} from './useApi';
