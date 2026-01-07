/**
 * =============================================================================
 * MIRA API HOOKS
 * =============================================================================
 * 
 * Custom React hooks for API data fetching and mutations.
 * These hooks provide a clean interface for components to interact with the API.
 * 
 * Features:
 * - Loading states
 * - Error handling
 * - Data caching (basic)
 * - Optimistic updates
 * - Automatic refetching
 * 
 * =============================================================================
 */

import { useState, useEffect, useCallback, useRef } from 'react';
import type {
  User,
  UserPreferences,
  ClothingItem,
  ClothingItemFilters,
  Outfit,
  OutfitFilters,
  Conversation,
  ApiError,
  PaginatedResponse,
  ClosetStats,
  GenerateOutfitResponse,
  OutfitCalendar,
} from '../../types/api.types';

import { AuthService } from '../api/auth.service';
import { ClosetService } from '../api/closet.service';
import { OutfitService } from '../api/outfit.service';
import { ConversationService } from '../api/conversation.service';

// =============================================================================
// GENERIC HOOK TYPES
// =============================================================================

interface UseQueryResult<T> {
  data: T | null;
  isLoading: boolean;
  error: ApiError | null;
  refetch: () => Promise<void>;
}

interface UseMutationResult<T, V> {
  mutate: (variables: V) => Promise<T>;
  data: T | null;
  isLoading: boolean;
  error: ApiError | null;
  reset: () => void;
}

interface UsePaginatedQueryResult<T> {
  data: T[];
  isLoading: boolean;
  error: ApiError | null;
  pagination: {
    page: number;
    totalPages: number;
    total: number;
    hasNext: boolean;
    hasPrevious: boolean;
  } | null;
  refetch: () => Promise<void>;
  loadMore: () => Promise<void>;
  setPage: (page: number) => void;
}

// =============================================================================
// GENERIC HOOKS
// =============================================================================

/**
 * Generic query hook for data fetching
 */
function useQuery<T>(
  queryFn: () => Promise<T>,
  deps: unknown[] = []
): UseQueryResult<T> {
  const [data, setData] = useState<T | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const isMounted = useRef(true);

  const fetch = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const result = await queryFn();
      if (isMounted.current) {
        setData(result);
      }
    } catch (err) {
      if (isMounted.current) {
        setError(err as ApiError);
      }
    } finally {
      if (isMounted.current) {
        setIsLoading(false);
      }
    }
  }, deps);

  useEffect(() => {
    isMounted.current = true;
    fetch();
    return () => {
      isMounted.current = false;
    };
  }, [fetch]);

  return { data, isLoading, error, refetch: fetch };
}

/**
 * Generic mutation hook for data modifications
 */
function useMutation<T, V>(
  mutationFn: (variables: V) => Promise<T>
): UseMutationResult<T, V> {
  const [data, setData] = useState<T | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const mutate = useCallback(async (variables: V): Promise<T> => {
    setIsLoading(true);
    setError(null);
    try {
      const result = await mutationFn(variables);
      setData(result);
      return result;
    } catch (err) {
      setError(err as ApiError);
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, [mutationFn]);

  const reset = useCallback(() => {
    setData(null);
    setError(null);
    setIsLoading(false);
  }, []);

  return { mutate, data, isLoading, error, reset };
}

// =============================================================================
// AUTH HOOKS
// =============================================================================

/**
 * Hook for user authentication state
 */
export function useAuth() {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isAuthenticated, setIsAuthenticated] = useState(false);

  const loadUser = useCallback(async () => {
    try {
      const userData = await AuthService.getProfile();
      setUser(userData);
      setIsAuthenticated(true);
    } catch {
      setUser(null);
      setIsAuthenticated(false);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadUser();

    // Listen for logout events
    const handleLogout = () => {
      setUser(null);
      setIsAuthenticated(false);
    };

    window.addEventListener('auth:logout', handleLogout);
    return () => window.removeEventListener('auth:logout', handleLogout);
  }, [loadUser]);

  const login = useCallback(async (email: string, password: string) => {
    const result = await AuthService.login({ email, password });
    setUser(result.user);
    setIsAuthenticated(true);
    return result;
  }, []);

  const register = useCallback(async (email: string, password: string, name: string) => {
    const result = await AuthService.register({ email, password, name });
    setUser(result.user);
    setIsAuthenticated(true);
    return result;
  }, []);

  const logout = useCallback(async () => {
    await AuthService.logout();
    setUser(null);
    setIsAuthenticated(false);
  }, []);

  const updateProfile = useCallback(async (data: Partial<Pick<User, 'name' | 'email'>>, avatar?: File) => {
    const updatedUser = await AuthService.updateProfile(data, avatar);
    setUser(updatedUser);
    return updatedUser;
  }, []);

  return {
    user,
    isLoading,
    isAuthenticated,
    login,
    register,
    logout,
    updateProfile,
    refetch: loadUser,
  };
}

/**
 * Hook for user preferences
 */
export function usePreferences() {
  const query = useQuery(() => AuthService.getPreferences());
  
  const updateMutation = useMutation((data: Partial<UserPreferences>) => 
    AuthService.updatePreferences(data)
  );

  return {
    preferences: query.data,
    isLoading: query.isLoading,
    error: query.error,
    updatePreferences: updateMutation.mutate,
    isUpdating: updateMutation.isLoading,
    refetch: query.refetch,
  };
}

// =============================================================================
// CLOSET HOOKS
// =============================================================================

/**
 * Hook for closet items with filtering and pagination
 */
export function useClosetItems(initialFilters?: ClothingItemFilters) {
  const [filters, setFilters] = useState<ClothingItemFilters>(initialFilters || {});
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<ClothingItem[]>([]);
  const [pagination, setPagination] = useState<UsePaginatedQueryResult<ClothingItem>['pagination']>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const fetch = useCallback(async (pageNum: number = 1, append: boolean = false) => {
    setIsLoading(true);
    setError(null);
    try {
      const result = await ClosetService.getItems(filters, pageNum, 20);
      if (append) {
        setItems((prev: ClothingItem[]) => [...prev, ...result.data]);
      } else {
        setItems(result.data);
      }
      setPagination(result.pagination);
      setPage(pageNum);
    } catch (err) {
      setError(err as ApiError);
    } finally {
      setIsLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    fetch(1, false);
  }, [filters]);

  const loadMore = useCallback(async () => {
    if (pagination?.hasNext) {
      await fetch(page + 1, true);
    }
  }, [fetch, page, pagination]);

  const updateFilters = useCallback((newFilters: ClothingItemFilters) => {
    setFilters(newFilters);
    setPage(1);
  }, []);

  return {
    items,
    isLoading,
    error,
    pagination,
    filters,
    setFilters: updateFilters,
    loadMore,
    refetch: () => fetch(1, false),
  };
}

/**
 * Hook for a single closet item
 */
export function useClosetItem(id: string | null) {
  return useQuery(
    () => id ? ClosetService.getItemById(id) : Promise.resolve(null as unknown as ClothingItem),
    [id]
  );
}

/**
 * Hook for closet statistics
 */
export function useClosetStats() {
  return useQuery(() => ClosetService.getClosetStats());
}

/**
 * Hook for adding items to closet
 */
export function useAddClosetItem() {
  return useMutation(ClosetService.createItem);
}

/**
 * Hook for updating closet items
 */
export function useUpdateClosetItem() {
  return useMutation(({ id, data }: { id: string; data: Parameters<typeof ClosetService.updateItem>[1] }) =>
    ClosetService.updateItem(id, data)
  );
}

/**
 * Hook for deleting closet items
 */
export function useDeleteClosetItem() {
  return useMutation((id: string) => ClosetService.deleteItem(id));
}

/**
 * Hook for toggling item favorite status
 */
export function useToggleFavorite() {
  return useMutation(({ id, isFavorite }: { id: string; isFavorite: boolean }) =>
    ClosetService.toggleFavorite(id, isFavorite)
  );
}

/**
 * Hook for recent items
 */
export function useRecentItems(limit: number = 8) {
  return useQuery(() => ClosetService.getRecentItems(limit), [limit]);
}

// =============================================================================
// OUTFIT HOOKS
// =============================================================================

/**
 * Hook for outfits with filtering and pagination
 */
export function useOutfits(initialFilters?: OutfitFilters) {
  const [filters, setFilters] = useState<OutfitFilters>(initialFilters || {});
  const [page, setPage] = useState(1);
  const [outfits, setOutfits] = useState<Outfit[]>([]);
  const [pagination, setPagination] = useState<UsePaginatedQueryResult<Outfit>['pagination']>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const fetch = useCallback(async (pageNum: number = 1, append: boolean = false) => {
    setIsLoading(true);
    setError(null);
    try {
      const result = await OutfitService.getOutfits(filters, pageNum, 20);
      if (append) {
        setOutfits((prev: Outfit[]) => [...prev, ...result.data]);
      } else {
        setOutfits(result.data);
      }
      setPagination(result.pagination);
      setPage(pageNum);
    } catch (err) {
      setError(err as ApiError);
    } finally {
      setIsLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    fetch(1, false);
  }, [filters]);

  const loadMore = useCallback(async () => {
    if (pagination?.hasNext) {
      await fetch(page + 1, true);
    }
  }, [fetch, page, pagination]);

  return {
    outfits,
    isLoading,
    error,
    pagination,
    filters,
    setFilters,
    loadMore,
    refetch: () => fetch(1, false),
  };
}

/**
 * Hook for a single outfit
 */
export function useOutfit(id: string | null) {
  return useQuery(
    () => id ? OutfitService.getOutfitById(id) : Promise.resolve(null as unknown as Outfit),
    [id]
  );
}

/**
 * Hook for creating outfits
 */
export function useCreateOutfit() {
  return useMutation(OutfitService.createOutfit);
}

/**
 * Hook for updating outfits
 */
export function useUpdateOutfit() {
  return useMutation(({ id, data }: { id: string; data: Parameters<typeof OutfitService.updateOutfit>[1] }) =>
    OutfitService.updateOutfit(id, data)
  );
}

/**
 * Hook for deleting outfits
 */
export function useDeleteOutfit() {
  return useMutation((id: string) => OutfitService.deleteOutfit(id));
}

/**
 * Hook for AI outfit generation
 */
export function useGenerateOutfit() {
  return useMutation(OutfitService.generateOutfit);
}

/**
 * Hook for random outfit generation
 */
export function useGenerateRandomOutfit() {
  return useMutation(({ excludeItemIds, includeCategories }: { 
    excludeItemIds?: string[]; 
    includeCategories?: string[] 
  }) => OutfitService.generateRandomOutfit(excludeItemIds, includeCategories));
}

/**
 * Hook for outfit calendar
 */
export function useOutfitCalendar(month: string) {
  return useQuery(() => OutfitService.getOutfitCalendar(month), [month]);
}

/**
 * Hook for scheduling outfits
 */
export function useScheduleOutfit() {
  return useMutation(({ outfitId, schedule }: { 
    outfitId: string; 
    schedule: Parameters<typeof OutfitService.scheduleOutfit>[1] 
  }) => OutfitService.scheduleOutfit(outfitId, schedule));
}

/**
 * Hook for saved/favorite outfits
 */
export function useFavoriteOutfits() {
  const [page, setPage] = useState(1);
  const [outfits, setOutfits] = useState<Outfit[]>([]);
  const [pagination, setPagination] = useState<UsePaginatedQueryResult<Outfit>['pagination']>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const fetch = useCallback(async (pageNum: number = 1) => {
    setIsLoading(true);
    try {
      const result = await OutfitService.getFavoriteOutfits(pageNum, 20);
      setOutfits(pageNum === 1 ? result.data : [...outfits, ...result.data]);
      setPagination(result.pagination);
      setPage(pageNum);
    } catch (err) {
      setError(err as ApiError);
    } finally {
      setIsLoading(false);
    }
  }, [outfits]);

  useEffect(() => {
    fetch(1);
  }, []);

  return {
    outfits,
    isLoading,
    error,
    pagination,
    loadMore: () => pagination?.hasNext && fetch(page + 1),
    refetch: () => fetch(1),
  };
}

// =============================================================================
// CONVERSATION HOOKS
// =============================================================================

/**
 * Hook for Mira conversation
 */
export function useConversation() {
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const startConversation = useCallback(async (initialMessage?: string) => {
    setIsLoading(true);
    setError(null);
    try {
      const conv = await ConversationService.startConversation({ initialMessage });
      setConversation(conv);
      return conv;
    } catch (err) {
      setError(err as ApiError);
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const sendMessage = useCallback(async (content: string, options?: {
    isVoice?: boolean;
    audioData?: string;
    cameraFrame?: string;
  }) => {
    if (!conversation) {
      throw new Error('No active conversation');
    }
    
    setIsSending(true);
    setError(null);
    try {
      const response = await ConversationService.sendMessage(conversation.id, {
        content,
        ...options,
      });
      
      // Update conversation with new messages
      setConversation((prev: Conversation | null) => {
        if (!prev) return prev;
        return {
          ...prev,
          messages: [
            ...prev.messages,
            { id: Date.now().toString(), role: 'user' as const, content, timestamp: new Date().toISOString() },
            response.message,
          ],
        };
      });
      
      return response;
    } catch (err) {
      setError(err as ApiError);
      throw err;
    } finally {
      setIsSending(false);
    }
  }, [conversation]);

  const endConversation = useCallback(async () => {
    if (!conversation) return;
    
    try {
      await ConversationService.endConversation(conversation.id);
      setConversation(null);
    } catch (err) {
      setError(err as ApiError);
      throw err;
    }
  }, [conversation]);

  return {
    conversation,
    isLoading,
    isSending,
    error,
    startConversation,
    sendMessage,
    endConversation,
    clearConversation: () => setConversation(null),
  };
}

/**
 * Hook for voice transcription
 */
export function useVoiceTranscription() {
  return useMutation((audioData: string | File) => 
    ConversationService.transcribeAudio(audioData)
  );
}

/**
 * Hook for text-to-speech
 */
export function useTextToSpeech() {
  return useMutation((text: string) => 
    ConversationService.synthesizeVoice(text)
  );
}

/**
 * Hook for quick advice (stateless)
 */
export function useQuickAdvice() {
  return useMutation(({ question, context }: { 
    question: string; 
    context?: Parameters<typeof ConversationService.getQuickAdvice>[1] 
  }) => ConversationService.getQuickAdvice(question, context));
}

/**
 * Hook for daily suggestion
 */
export function useDailySuggestion(date?: string) {
  return useQuery(() => ConversationService.getDailySuggestion(date), [date]);
}

// =============================================================================
// IMAGE HOOKS
// =============================================================================

/**
 * Hook for image upload
 */
export function useImageUpload() {
  return useMutation(({ file, type, removeBackground }: {
    file: File;
    type?: 'clothing' | 'outfit' | 'avatar';
    removeBackground?: boolean;
  }) => ClosetService.uploadImage(file, type, removeBackground));
}

/**
 * Hook for image analysis
 */
export function useImageAnalysis() {
  return useMutation((image: File | string) => ClosetService.analyzeImage(image));
}
