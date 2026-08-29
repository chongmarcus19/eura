import { AppText as Text } from "../components/ui/AppText";
import React, { useState, useEffect, useCallback, useMemo, useRef } from "react";
import {
  View,
  FlatList,
  TouchableOpacity,
  Pressable,
  RefreshControl,
  Linking,
  Modal,
  AppState,
  ScrollView,
  TextInput,
  AccessibilityInfo,
  Keyboard,
  KeyboardAvoidingView,
  Platform,
  type LayoutChangeEvent,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
} from "react-native";
import { Image } from "expo-image";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { MartSkeleton } from "../components/Skeleton";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";
import {
  ExternalLink,
  AlertCircle,
  X,
  Target,
  ImageIcon,
  Heart,
  ThumbsUp,
  ThumbsDown,
  Send,
  Check,
  Info,
  ChevronRight,
} from "lucide-react-native";
import Animated, {
  Easing,
  FadeInDown,
  FadeOut,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  runOnJS,
  withDelay,
  withSequence,
  withTiming,
} from "react-native-reanimated";
import * as WebBrowser from "expo-web-browser";

import { Dialog } from "../components/ui/Dialog";
import { HangerLoader } from "../components/ui/HangerLoader";
import { ConstellationBackdrop } from "../components/ui/ConstellationBackdrop";
import { ProductImage } from "../components/ui/ProductImage";
import { useIsFocused } from "@react-navigation/native";
import { useSidebar } from "../contexts/SidebarContext";
import { useAuth } from "../contexts/AuthContext";
import { useTheme } from "../theme/ThemeContext";
import { martService } from "../services/api/mart.service";
import { MartProduct, MartFeedResponse, MartFilters, MartLook } from "../services/api/mart.types";
import { trackEvent, startAnalytics, stopAnalytics } from "../services/api/mart-analytics.service";
import { withAlpha } from "../utils/withAlpha";
import { FeatureFlags } from "../config/featureFlags";
import { FirstMartBuildScreen } from "../components/mart/FirstMartBuildScreen";
import { MartProductCard } from "../components/mart/MartProductCard";
import { EuraOrbMark } from "../components/MiraOrb";

// `MartImage` moved to components/ui/ProductImage as `ProductImage` — the Live screen's shop
// cards need the same proxy-with-fallback behavior, and the cooldown breaker should be one
// shared circuit, not a copy per screen. Aliased here so the call sites below read unchanged.
const MartImage = ProductImage;

// ---------------------------------------------------------------------------
// Display text helpers — generate copy from structured fields, not gap_title
// ---------------------------------------------------------------------------

const PLURAL_MAP: Record<string, string> = {
  top: "tops",
  dress: "dresses",
  accessory: "accessories",
};
function pluralize(cat: string): string {
  if (!cat) return "items";
  const lower = cat.toLowerCase();
  return PLURAL_MAP[lower] ?? (lower.endsWith("s") ? lower : `${lower}s`);
}

// Product details use Eura's own `rationale` and `origin`, not the retired
// closet-gap fields. The grid itself intentionally stays focused on product info.

function getDetailText(item: MartProduct): string {
  if (item.rationale?.trim()) return item.rationale.trim();
  const cat = item.category || item.gap_category;
  if (cat) return `A ${cat} piece Eura picked for your taste.`;
  return "Eura picked this for your taste.";
}

// Module scope: a stable identity, and it never needs a closure.
const martKeyExtractor = (item: MartProduct) => `${item.origin}-${item.product_id}`;
const martIntroSeenKey = (userId: string) => `martIntroSeen:${userId}`;

export function MartScreen() {
  const { setActiveScreen, martGap, setMartGap } = useSidebar();
  const { user } = useAuth();
  const { colors } = useTheme();
  const isFocused = useIsFocused();
  const insets = useSafeAreaInsets();
  const reduceMotion = useReducedMotion();

  // Feed state
  const [feedData, setFeedData] = useState<MartFeedResponse | null>(null);
  const [items, setItems] = useState<MartProduct[]>([]);
  const [looks, setLooks] = useState<MartLook[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [isPullingToRefresh, setIsPullingToRefresh] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // First-drop background build: the backend returns `building: true` with an empty drop
  // (the build is ~50s, past our HTTP timeout). Keep the skeleton up and poll until it lands.
  const [isBuilding, setIsBuilding] = useState(false);
  const buildPollRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const buildAttemptsRef = useRef(0);
  const buildShownAtRef = useRef<number | null>(null);
  const fetchFeedRef = useRef<(showRefresh?: boolean, retryBuild?: boolean) => void>(() => {});
  const BUILD_POLL_MS = 4000;
  const MAX_BUILD_POLLS = 30; // ~2 min, then surface a retry rather than spinning forever

  // Pagination — refs avoid stale closures in onEndReached
  const [hasMore, setHasMore] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const pageRef = useRef(1);
  const hasMoreRef = useRef(false);
  const loadingMoreRef = useRef(false);

  // Bookmarks
  const [bookmarkedIds, setBookmarkedIds] = useState<Set<string>>(new Set());
  // Read side of the toggle. toggleBookmark has to know the CURRENT state to pick
  // POST vs DELETE, but taking `bookmarkedIds` as a dependency gave the callback a
  // new identity on every tap — which defeats React.memo on the card and puts every
  // tile back in the re-render. The ref lets the callback stay stable forever.
  const bookmarkedIdsRef = useRef<Set<string>>(bookmarkedIds);
  bookmarkedIdsRef.current = bookmarkedIds;
  // In-flight guard. Without it a rapid double-tap fires POST and DELETE
  // concurrently and whichever the server finishes last wins, silently.
  const bookmarkingIdsRef = useRef<Set<string>>(new Set());
  const [showSaved, setShowSaved] = useState(false);
  const [savedItems, setSavedItems] = useState<MartProduct[]>([]);
  const [isSavedLoading, setIsSavedLoading] = useState(false);
  const savedFetchPromiseRef = useRef<Promise<void> | null>(null);
  const hasLoadedSavedItemsRef = useRef(false);
  const previousMartFocusRef = useRef(isFocused);
  const hasPresentedInitialCardsRef = useRef(false);

  // Filters
  const [showFilterDialog, setShowFilterDialog] = useState(false);
  const [filters, setFilters] = useState<MartFilters>({ categories: [], brands: [] });

  // Detail modal
  const [selectedItem, setSelectedItem] = useState<MartProduct | null>(null);
  // handleBuy only reads this for analytics, and it must not become a dependency —
  // see the comment on handleBuy for what a fresh identity there costs.
  const selectedItemRef = useRef<MartProduct | null>(selectedItem);
  selectedItemRef.current = selectedItem;

  // Feed shaping — written feedback has a deliberate submit guard because the backend records
  // duplicate messages as independent taste magnitudes.
  const [feedbackText, setFeedbackText] = useState("");
  const [isFeedbackFocused, setIsFeedbackFocused] = useState(false);
  const [showFeedbackComposer, setShowFeedbackComposer] = useState(false);
  const [showMartInfo, setShowMartInfo] = useState(false);
  const [showMartIntro, setShowMartIntro] = useState(false);
  const [hasSeenMartIntro, setHasSeenMartIntro] = useState<boolean | null>(null);
  const [isSubmittingFeedback, setIsSubmittingFeedback] = useState(false);
  const [feedbackReply, setFeedbackReply] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [feedbackStatus, setFeedbackStatus] = useState<"idle" | "success" | "error">("idle");
  const feedbackReceiptTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [reactingIds, setReactingIds] = useState<Set<string>>(new Set());
  const [reactionsByProductId, setReactionsByProductId] = useState<
    Record<string, "positive" | "negative">
  >({});
  // Same reasoning as bookmarkedIdsRef: handleReaction needs to read both to decide
  // undo-vs-block, and depending on them made it a fresh callback per reaction.
  const reactingIdsRef = useRef<Set<string>>(reactingIds);
  reactingIdsRef.current = reactingIds;
  const reactionsRef = useRef<Record<string, "positive" | "negative">>(reactionsByProductId);
  reactionsRef.current = reactionsByProductId;

  const feedbackFocus = useSharedValue(0);
  useEffect(() => {
    feedbackFocus.value = withTiming(isFeedbackFocused && feedbackStatus !== "error" ? 1 : 0, {
      duration: 180,
      easing: Easing.out(Easing.quad),
    });
  }, [feedbackFocus, feedbackStatus, isFeedbackFocused]);
  const feedbackFocusStyle = useAnimatedStyle(() => ({
    opacity: feedbackFocus.value,
  }));

  const feedbackShake = useSharedValue(0);
  const feedbackSuccessPulse = useSharedValue(0);
  const feedbackInteractionStyle = useAnimatedStyle(() => ({
    transform: [
      { translateX: feedbackShake.value },
      { scale: 1 + feedbackSuccessPulse.value * 0.015 },
    ],
  }));
  const feedbackSuccessGlowStyle = useAnimatedStyle(() => ({
    opacity: feedbackSuccessPulse.value,
    transform: [{ scale: 1 + feedbackSuccessPulse.value * 0.02 }],
  }));

  // The Mart launcher stays visually idle so it cannot be mistaken for an
  // active voice control. It only responds to the user's touch.
  const feedbackLauncherPress = useSharedValue(0);
  const feedbackLauncherOrbStyle = useAnimatedStyle(() => ({
    opacity: 1 - feedbackLauncherPress.value * 0.12,
    transform: [{ scale: 1 - feedbackLauncherPress.value * 0.06 }],
  }));

  const feedbackSheetProgress = useSharedValue(0);
  const feedbackBackdropStyle = useAnimatedStyle(() => ({
    opacity: feedbackSheetProgress.value,
  }));
  const feedbackSheetStyle = useAnimatedStyle(() => ({
    opacity: 0.96 + feedbackSheetProgress.value * 0.04,
    transform: [{ translateY: (1 - feedbackSheetProgress.value) * 20 }],
  }));

  const martTabX = useSharedValue(0);
  const martTabWidth = useSharedValue(0);
  const martContentOpacity = useSharedValue(1);
  const martContentOffset = useSharedValue(0);
  const martTabTransitionRef = useRef(false);
  const martTabLayoutsRef = useRef<
    Partial<Record<"forYou" | "saved", { x: number; width: number }>>
  >({});
  const martTabIndicatorStyle = useAnimatedStyle(() => ({
    left: martTabX.value,
    width: martTabWidth.value,
  }));
  const martContentStyle = useAnimatedStyle(() => ({
    opacity: martContentOpacity.value,
    transform: [{ translateX: martContentOffset.value }],
  }));

  const detailImageProgress = useSharedValue(0);
  const detailMetadataProgress = useSharedValue(0);
  const detailImageStyle = useAnimatedStyle(() => ({
    opacity: 0.92 + detailImageProgress.value * 0.08,
    transform: [{ scale: 0.985 + detailImageProgress.value * 0.015 }],
  }));
  const detailMetadataStyle = useAnimatedStyle(() => ({
    opacity: detailMetadataProgress.value,
    transform: [{ translateY: (1 - detailMetadataProgress.value) * 6 }],
  }));

  useEffect(() => {
    const layout = martTabLayoutsRef.current[showSaved ? "saved" : "forYou"];
    if (layout) {
      martTabX.value = withTiming(layout.x, {
        duration: reduceMotion ? 1 : 190,
        easing: Easing.out(Easing.cubic),
      });
      martTabWidth.value = withTiming(layout.width, {
        duration: reduceMotion ? 1 : 190,
        easing: Easing.out(Easing.cubic),
      });
    }
  }, [martTabWidth, martTabX, reduceMotion, showSaved]);

  useEffect(() => {
    if (!showFeedbackComposer) return;
    feedbackSheetProgress.value = 0;
    feedbackSheetProgress.value = withTiming(1, {
      duration: reduceMotion ? 1 : 240,
      easing: Easing.out(Easing.cubic),
    });
  }, [feedbackSheetProgress, reduceMotion, showFeedbackComposer]);

  useEffect(() => {
    if (!selectedItem) return;
    detailImageProgress.value = 0;
    detailMetadataProgress.value = 0;
    detailImageProgress.value = withTiming(1, {
      duration: reduceMotion ? 1 : 220,
      easing: Easing.out(Easing.cubic),
    });
    detailMetadataProgress.value = withDelay(
      reduceMotion ? 0 : 45,
      withTiming(1, {
        duration: reduceMotion ? 1 : 190,
        easing: Easing.out(Easing.cubic),
      }),
    );
  }, [detailImageProgress, detailMetadataProgress, reduceMotion, selectedItem]);

  const handleMartTabLayout = useCallback(
    (tab: "forYou" | "saved", event: LayoutChangeEvent) => {
      const { x, width } = event.nativeEvent.layout;
      martTabLayoutsRef.current[tab] = { x, width };
      const isSelected = tab === (showSaved ? "saved" : "forYou");
      if (isSelected && martTabWidth.value === 0) {
        martTabX.value = x;
        martTabWidth.value = width;
      }
    },
    [martTabWidth, martTabX, showSaved],
  );

  useEffect(
    () => () => {
      if (feedbackReceiptTimerRef.current) clearTimeout(feedbackReceiptTimerRef.current);
    },
    [],
  );

  // Track when feed was last fetched to detect staleness
  const lastFetchTime = useRef<number>(0);
  const STALE_THRESHOLD_MS = 5 * 60 * 1000; // 5 minutes

  // Server truth for which items are hearted.
  //
  // This used to run on mount and nowhere else, so bookmarkedIds drifted from the
  // record the moment anything changed it elsewhere. It is now also re-pulled after
  // a feed fetch and after a saved-items fetch.
  const syncBookmarkIds = useCallback(() => {
    martService
      .getBookmarkIds()
      .then((ids) => setBookmarkedIds(new Set(ids)))
      .catch(() => {});
  }, []);

  useEffect(() => {
    syncBookmarkIds();
  }, [syncBookmarkIds]);

  // Fetch saved/bookmarked items from backend.
  //
  // This is load-bearing now. toggleBookmark no longer strips un-hearted items from
  // savedItems optimistically (that was what broke undo), so this fetch is what
  // actually removes them from the list.
  const fetchSavedItems = useCallback((): Promise<void> => {
    // Tab presses, focus restoration, and pull-to-refresh can converge on this
    // function. Share one request so their loading updates cannot race and flash
    // the grid between skeleton and content.
    if (savedFetchPromiseRef.current) return savedFetchPromiseRef.current;

    const showInitialLoader = !hasLoadedSavedItemsRef.current;
    if (showInitialLoader) setIsSavedLoading(true);

    const request = martService
      .getBookmarks()
      .then((response) => {
        setSavedItems(response);
        // The list IS the bookmark set — take it as truth rather than trusting
        // whatever local toggling has accumulated since the last sync.
        setBookmarkedIds(new Set(response.map((product) => product.product_id)));
      })
      .catch((err) => {
        console.error("Error fetching saved items:", err);
        if (!hasLoadedSavedItemsRef.current) setSavedItems([]);
      })
      .finally(() => {
        hasLoadedSavedItemsRef.current = true;
        if (showInitialLoader) setIsSavedLoading(false);
        if (savedFetchPromiseRef.current === request) savedFetchPromiseRef.current = null;
      });

    savedFetchPromiseRef.current = request;
    return request;
  }, []);

  const finishMartTabTransition = useCallback(
    (targetSaved: boolean, direction: number) => {
      setShowSaved(targetSaved);
      martContentOffset.value = direction * 6;
      martContentOpacity.value = 0;
      martContentOffset.value = withTiming(0, {
        duration: 160,
        easing: Easing.out(Easing.cubic),
      });
      martContentOpacity.value = withTiming(1, {
        duration: 160,
        easing: Easing.out(Easing.cubic),
      });
      martTabTransitionRef.current = false;
    },
    [martContentOffset, martContentOpacity],
  );

  const handleMartTabChange = useCallback(
    (targetSaved: boolean) => {
      if (targetSaved === showSaved || martTabTransitionRef.current) return;

      // Begin fetching while the current panel leaves so Saved is more likely to
      // be ready by the time its entrance starts.
      if (targetSaved) void fetchSavedItems();

      if (reduceMotion) {
        setShowSaved(targetSaved);
        martContentOffset.value = 0;
        martContentOpacity.value = 1;
        return;
      }

      martTabTransitionRef.current = true;
      const direction = targetSaved ? 1 : -1;
      martContentOffset.value = withTiming(-direction * 6, {
        duration: 110,
        easing: Easing.in(Easing.cubic),
      });
      martContentOpacity.value = withTiming(
        0,
        { duration: 110, easing: Easing.in(Easing.cubic) },
        (finished) => {
          if (finished) runOnJS(finishMartTabTransition)(targetSaved, direction);
        },
      );
    },
    [
      fetchSavedItems,
      finishMartTabTransition,
      martContentOffset,
      martContentOpacity,
      reduceMotion,
      showSaved,
    ],
  );

  // Re-pull Saved only when the user returns to Mart with that tab already open.
  // Opening Saved is handled by the tab press above; treating showSaved itself as
  // a focus event was the duplicate request that made the cards flash.
  useEffect(() => {
    const regainedFocus = isFocused && !previousMartFocusRef.current;
    previousMartFocusRef.current = isFocused;
    if (regainedFocus && showSaved) void fetchSavedItems();
  }, [fetchSavedItems, isFocused, showSaved]);

  // Fetch feed (page 1 or reset)
  const fetchFeed = useCallback(async (showRefresh = false, retryBuild = false) => {
    if (showRefresh) {
      setIsRefreshing(true);
    } else {
      setIsLoading(true);
    }
    setError(null);

    try {
      const response = await martService.getFeed(3, 1, retryBuild);
      setFeedData(response);
      setItems(response.items);
      setLooks(response.looks ?? []);
      // Rehydrate the card lock from SERVER truth, on every drop that lands.
      //
      // This state used to be local-only, which meant an app restart re-opened every card the
      // user had already reacted to — and a second tap wrote a SECOND weight into the taste
      // ledger. The backend now refuses the duplicate write, but without this the card still
      // renders un-reacted, so the user sees a heart that does nothing. Server truth also
      // survives a reinstall and follows the user across devices.
      setReactionsByProductId(response.reactions ?? {});
      // Bookmarks are not on the feed payload, so ask for them separately rather
      // than letting the local set drift across a refresh. Called inline rather than
      // through syncBookmarkIds so fetchFeed keeps its empty dependency array — it is
      // re-entered from a setTimeout poll and must not be re-created underneath it.
      martService
        .getBookmarkIds()
        .then((ids) => setBookmarkedIds(new Set(ids)))
        .catch(() => {});
      pageRef.current = 1;
      setHasMore(response.has_more);
      hasMoreRef.current = response.has_more;
      lastFetchTime.current = Date.now();

      // Eura is still assembling the first drop — keep the skeleton and re-fetch shortly.
      setIsBuilding(!!response.building);
      if (response.build_failed) {
        buildAttemptsRef.current = 0;
        setIsBuilding(false);
        setError(response.message || "Eura couldn't build your drop. Tap Retry to try again.");
      } else if (response.building) {
        if (buildAttemptsRef.current < MAX_BUILD_POLLS) {
          buildAttemptsRef.current += 1;
          buildPollRef.current = setTimeout(() => fetchFeedRef.current(), BUILD_POLL_MS);
        } else {
          setIsBuilding(false);
          setError("Your drop is taking longer than usual. Pull down to try again.");
        }
      } else {
        buildAttemptsRef.current = 0;
      }

      // Prefetch first batch of product images so they appear instantly
      const urls = response.items
        .slice(0, 10)
        .map((i) => i.image_url)
        .filter(Boolean);
      if (urls.length > 0) {
        Image.prefetch(urls);
      }
    } catch (err: any) {
      console.error("Error fetching mart feed:", err);
      setError(err.message || "Failed to load Mart feed");
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, []);

  // Load next page (infinite scroll) — uses refs to avoid stale closures
  const loadNextPage = useCallback(async () => {
    if (loadingMoreRef.current || !hasMoreRef.current) return;
    loadingMoreRef.current = true;
    setIsLoadingMore(true);
    try {
      const nextPage = pageRef.current + 1;
      const response = await martService.getFeed(3, nextPage);
      setItems((prev) => [...prev, ...response.items]);
      pageRef.current = nextPage;
      setHasMore(response.has_more);
      hasMoreRef.current = response.has_more;
      setFeedData((prev) =>
        prev ? { ...prev, item_count: (prev.item_count || 0) + response.item_count } : response,
      );

      // Prefetch next page images
      const urls = response.items.map((i) => i.image_url).filter(Boolean);
      if (urls.length > 0) {
        Image.prefetch(urls);
      }
    } catch (err: any) {
      console.error("Error loading next page:", err);
    } finally {
      loadingMoreRef.current = false;
      setIsLoadingMore(false);
    }
  }, []);

  // Keep a stable handle so the build poll can re-invoke the latest fetchFeed.
  useEffect(() => {
    fetchFeedRef.current = fetchFeed;
  }, [fetchFeed]);

  useEffect(() => {
    if (isBuilding && buildShownAtRef.current === null) {
      buildShownAtRef.current = Date.now();
      console.info("[Mart] first_build_screen_shown=true");
    } else if (!isBuilding && buildShownAtRef.current !== null) {
      console.info(`[Mart] first_build_screen_duration_ms=${Date.now() - buildShownAtRef.current}`);
      buildShownAtRef.current = null;
    }
  }, [isBuilding]);

  useEffect(() => {
    setActiveScreen("Mart");
    fetchFeed();
    startAnalytics();
    return () => {
      stopAnalytics();
      if (buildPollRef.current) clearTimeout(buildPollRef.current); // don't poll after unmount
    };
  }, []);

  // The pager mounts Mart before the user necessarily visits it, so reading the flag is
  // separate from presenting the intro. The user-scoped key lets two accounts sharing one
  // device each receive their own first-visit explanation without replaying it on logout/login.
  useEffect(() => {
    let cancelled = false;

    if (!user?.id) {
      setHasSeenMartIntro(null);
      return;
    }

    setHasSeenMartIntro(null);
    AsyncStorage.getItem(martIntroSeenKey(user.id))
      .then((seen) => {
        if (!cancelled) setHasSeenMartIntro(seen === "true");
      })
      .catch(() => {
        // Prefer showing a helpful first-use explanation over silently losing it when a read
        // fails. It remains single-shot for the current mount once presented below.
        if (!cancelled) setHasSeenMartIntro(false);
      });

    return () => {
      cancelled = true;
    };
  }, [user?.id]);

  useEffect(() => {
    const dropIsReady = !isLoading && !isBuilding && !error && items.length > 0;
    if (!isFocused || !user?.id || hasSeenMartIntro !== false || !dropIsReady || showSaved) return;

    // Mark it seen when it is presented, not merely when Mart mounts. That makes this a true
    // first VISIT while also preventing a force-quit during the card from replaying it later.
    setHasSeenMartIntro(true);
    setShowMartIntro(true);
    AsyncStorage.setItem(martIntroSeenKey(user.id), "true").catch(() => {
      // The in-memory guard still prevents a second presentation during this app session.
    });
  }, [
    error,
    hasSeenMartIntro,
    isBuilding,
    isFocused,
    isLoading,
    items.length,
    showSaved,
    user?.id,
  ]);

  // Impression dedup — persists for entire mount lifetime (never cleared on refresh)
  const impressedIds = useRef<Set<string>>(new Set());

  // Viewability config for impression tracking
  const viewabilityConfig = useRef({
    itemVisiblePercentThreshold: 50,
    minimumViewTime: 300,
  }).current;

  const onViewableItemsChanged = useRef(
    ({ viewableItems }: { viewableItems: Array<{ item: MartProduct }> }) => {
      for (const { item } of viewableItems) {
        if (!impressedIds.current.has(item.product_id)) {
          impressedIds.current.add(item.product_id);
          trackEvent("impression", item.product_id, item.origin, {
            mode: item.mode,
          });
        }
      }
    },
  ).current;

  // Auto-refresh when app returns to foreground if data is stale
  useEffect(() => {
    const subscription = AppState.addEventListener("change", (nextState) => {
      if (nextState === "active" && lastFetchTime.current > 0) {
        const elapsed = Date.now() - lastFetchTime.current;
        if (elapsed > STALE_THRESHOLD_MS) {
          fetchFeed(true);
        }
      }
    });
    return () => subscription.remove();
  }, [fetchFeed]);

  // Bookmark toggle
  const toggleBookmark = useCallback(async (item: MartProduct) => {
    const id = item.product_id;

    // In-flight guard. Two fast taps used to fire POST and DELETE concurrently and
    // let the server keep whichever finished last. Ignoring the second tap is safe:
    // the first tap's optimistic state is already the state the server will land on,
    // so the UI and the record agree either way.
    if (bookmarkingIdsRef.current.has(id)) return;

    const isBookmarked = bookmarkedIdsRef.current.has(id);
    trackEvent(isBookmarked ? "unlike" : "like", id, item.origin);
    // A bookmark is a shopping action. Taste direction is deliberately expressed by the thumbs
    // controls, so saving something does not silently mean "show me more of this."

    bookmarkingIdsRef.current.add(id);
    // Optimistic, and deliberately NOT touching savedItems.
    //
    // Un-hearting in the Saved view used to strip the card from the list, but only
    // the FAILURE path ever put it back — so re-hearting left the heart red over a
    // card that had vanished, and undo looked broken. It also stranded the detail
    // sheet over an item no longer in the list behind it. Letting the heart go grey
    // in place fixes both, and the next fetchSavedItems drops it for real.
    setBookmarkedIds((prev) => {
      const next = new Set(prev);
      if (isBookmarked) next.delete(id);
      else next.add(id);
      return next;
    });

    try {
      if (isBookmarked) await martService.removeBookmark(id);
      else await martService.addBookmark(item);
    } catch {
      // Revert on failure
      setBookmarkedIds((prev) => {
        const next = new Set(prev);
        if (isBookmarked) next.add(id);
        else next.delete(id);
        return next;
      });
    } finally {
      bookmarkingIdsRef.current.delete(id);
    }
  }, []);

  // TODO: move filtering server-side when feed > ~100 items
  //
  // Memoised: as a bare expression this produced a new array on every render, so
  // `data` changed identity on every heart tap and VirtualizedList had to reconcile
  // the whole grid. Dedupe lives here too — see keyExtractor below for why.
  const filteredItems = useMemo(() => {
    const source = showSaved ? savedItems : items;

    let filtered = source;
    if (!showSaved) {
      if (filters.categories.length > 0) {
        filtered = filtered.filter((item) => filters.categories.includes(item.gap_category || ""));
      }
      if (filters.brands.length > 0) {
        filtered = filtered.filter((item) => filters.brands.includes(item.brand));
      }
    }

    // keyExtractor no longer includes the array index, which means origin+product_id
    // has to actually be unique. It is a blended feed, so the same product can arrive
    // from two sources — and duplicate FlatList keys cause exactly the intermittent
    // render weirdness dropping the index was meant to remove.
    const seen = new Set<string>();
    const deduped: MartProduct[] = [];
    for (const item of filtered) {
      const key = `${item.origin}-${item.product_id}`;
      if (seen.has(key)) {
        if (__DEV__) {
          console.warn(`[Mart] Duplicate feed key dropped: ${key}`);
        }
        continue;
      }
      seen.add(key);
      deduped.push(item);
    }
    return deduped;
  }, [showSaved, savedItems, items, filters]);

  // The stagger gives the first Mart reveal some life, but replaying it whenever
  // the tab dataset changes reads as a refresh. Capture the initial render value;
  // subsequent mounts (Saved, returning to For You, pagination, filters) stay still.
  const animateCardEntrances = !hasPresentedInitialCardsRef.current && !showSaved;
  useEffect(() => {
    if (!isLoading && items.length > 0) hasPresentedInitialCardsRef.current = true;
  }, [isLoading, items.length]);

  // Derive filter options from feed data
  const availableCategories = [
    ...new Set(items.map((i) => i.gap_category).filter(Boolean)),
  ] as string[];
  availableCategories.sort();
  const availableBrands = [...new Set(items.map((i) => i.brand))].sort();

  const toggleFilter = (type: "categories" | "brands", value: string) => {
    setFilters((prev) => {
      const current = prev[type];
      const updated = current.includes(value)
        ? current.filter((v) => v !== value)
        : [...current, value];
      return { ...prev, [type]: updated };
    });
  };

  const handleItemPress = useCallback((item: MartProduct) => {
    trackEvent("card_click", item.product_id, item.origin, { mode: item.mode, brand: item.brand });
    trackEvent("modal_open", item.product_id, item.origin, { mode: item.mode });
    setSelectedItem(item);
    // Opening a card is intentionally a weak, implicit signal. It remains fire-and-forget so
    // a network problem never blocks product detail.
    martService.sendSignal(item.product_id, "interest");
    // No closet-integration scoring fetch — that /mart/feed/item path is retired by the
    // converged feed (mode is always "starter"). The detail modal renders Eura's rationale.
  }, []);

  const handleReaction = useCallback(
    async (item: Pick<MartProduct, "product_id">, signal: "positive" | "negative") => {
      if (reactingIdsRef.current.has(item.product_id)) return;

      // TAPPING THE SAME CONTROL AGAIN TAKES THE REACTION BACK.
      //
      // This used to be a hard no-op, which made a mis-tap permanent: a like or a dislike puts
      // the item on a terminal shelf, so it left the feed for good with no way back. Tapping the
      // OTHER control on an already-reacted card is still blocked — that is a mind-change, and
      // it means undoing first, which we make them do explicitly rather than guessing at.
      const existing = reactionsRef.current[item.product_id];
      const isUndo = existing === signal;
      if (existing && !isUndo) return;

      setFeedbackError(null);
      setReactingIds((previous) => new Set(previous).add(item.product_id));

      // OPTIMISTIC: the control flips the instant it is tapped, and the request runs behind it.
      // A taste signal is cheap and idempotent — the only thing a round-trip bought us was a
      // spinner where a colour should be. On failure or an unresolved item we put `previous`
      // back verbatim, so a rejected tap un-flips rather than lying.
      const previousReaction = reactionsRef.current[item.product_id];
      setReactionsByProductId((previous) => {
        const next = { ...previous };
        if (isUndo) {
          delete next[item.product_id];
        } else {
          next[item.product_id] = signal;
        }
        return next;
      });
      const revert = () =>
        setReactionsByProductId((previous) => {
          const next = { ...previous };
          if (previousReaction) {
            next[item.product_id] = previousReaction;
          } else {
            delete next[item.product_id];
          }
          return next;
        });

      try {
        const response = isUndo
          ? await martService.undoSignal(item.product_id)
          : await martService.recordSignal(item.product_id, signal);
        if (response.unresolved) {
          revert();
          setFeedbackError(
            isUndo
              ? "That reaction is no longer on record. Refresh to see the latest picks."
              : "That item is no longer in this drop. Refresh to see the latest picks.",
          );
          return;
        }
        // AN UNDO SAYS NOTHING (board id 23). It is a toggle: the control flips back and that is
        // the whole feedback. Rendering a bubble would have Eura narrating a button press, and
        // the backend returns an empty reply for exactly this reason. Anything it did return, we
        // would still ignore here.
        if (!isUndo) {
          setFeedbackReply(
            response.reply ||
              (signal === "positive"
                ? "Got it — Eura will show you more in this direction."
                : "Got it — Eura will steer away from this."),
          );
        }
      } catch {
        revert();
        setFeedbackError(
          isUndo
            ? "Eura couldn't undo that. Please try again."
            : "Eura couldn't save that reaction. Please try again.",
        );
      } finally {
        setReactingIds((previous) => {
          const next = new Set(previous);
          next.delete(item.product_id);
          return next;
        });
      }
    },
    // Reads go through refs so this stays referentially stable — see reactingIdsRef.
    [],
  );

  const handleFeedbackSubmit = useCallback(async () => {
    const message = feedbackText.trim();
    if (!message || isSubmittingFeedback) return;

    if (feedbackReceiptTimerRef.current) {
      clearTimeout(feedbackReceiptTimerRef.current);
      feedbackReceiptTimerRef.current = null;
    }
    setIsSubmittingFeedback(true);
    setFeedbackStatus("idle");
    setFeedbackReply(null);
    setFeedbackError(null);
    try {
      const response = await martService.sendFeedback(message);
      // A dead-end message can still produce a conversational turn and can inherit an already-dirty
      // ledger. `accepted` is the server's explicit answer to whether this request actually landed.
      if (response.unresolved || !response.accepted) {
        const errorMessage =
          response.reply || "Eura couldn't apply that request. Please try again.";
        setFeedbackStatus("error");
        setFeedbackError(errorMessage);
        feedbackShake.value = withSequence(
          withTiming(-8, { duration: 55 }),
          withTiming(8, { duration: 55 }),
          withTiming(-6, { duration: 55 }),
          withTiming(6, { duration: 55 }),
          withTiming(0, { duration: 70 }),
        );
        AccessibilityInfo.announceForAccessibility(errorMessage);
        return;
      }
      const successMessage = response.reply || "Got it — Eura has noted that direction.";
      setFeedbackText("");
      setFeedbackStatus("success");
      setFeedbackReply(successMessage);
      feedbackSuccessPulse.value = withSequence(
        withTiming(1, { duration: 220, easing: Easing.out(Easing.quad) }),
        withTiming(0, { duration: 520, easing: Easing.inOut(Easing.quad) }),
      );
      AccessibilityInfo.announceForAccessibility(successMessage);
      feedbackReceiptTimerRef.current = setTimeout(() => {
        setFeedbackStatus("idle");
        setFeedbackReply(null);
        feedbackReceiptTimerRef.current = null;
      }, 5000);
    } catch {
      const errorMessage = "That didn't reach Eura. Please try again.";
      setFeedbackStatus("error");
      setFeedbackError(errorMessage);
      feedbackShake.value = withSequence(
        withTiming(-8, { duration: 55 }),
        withTiming(8, { duration: 55 }),
        withTiming(-6, { duration: 55 }),
        withTiming(6, { duration: 55 }),
        withTiming(0, { duration: 70 }),
      );
      AccessibilityInfo.announceForAccessibility(errorMessage);
    } finally {
      setIsSubmittingFeedback(false);
    }
  }, [feedbackText, feedbackShake, feedbackSuccessPulse, isSubmittingFeedback]);

  const handleFeedbackTextChange = useCallback(
    (text: string) => {
      setFeedbackText(text);
      if (feedbackStatus !== "idle") {
        if (feedbackReceiptTimerRef.current) {
          clearTimeout(feedbackReceiptTimerRef.current);
          feedbackReceiptTimerRef.current = null;
        }
        setFeedbackStatus("idle");
        setFeedbackReply(null);
        setFeedbackError(null);
      }
    },
    [feedbackStatus],
  );

  const finishFeedbackComposerClose = useCallback(() => {
    setShowFeedbackComposer(false);
  }, []);

  const closeFeedbackComposer = useCallback(() => {
    Keyboard.dismiss();
    setIsFeedbackFocused(false);
    feedbackSheetProgress.value = withTiming(
      0,
      {
        duration: reduceMotion ? 1 : 180,
        easing: Easing.in(Easing.cubic),
      },
      (finished) => {
        if (finished) runOnJS(finishFeedbackComposerClose)();
      },
    );
  }, [feedbackSheetProgress, finishFeedbackComposerClose, reduceMotion]);

  const handleFeedScroll = useCallback((event: NativeSyntheticEvent<NativeScrollEvent>) => {
    const isPulling = event.nativeEvent.contentOffset.y < -8;
    setIsPullingToRefresh((previous) => (previous === isPulling ? previous : isPulling));
  }, []);

  // Buy action
  // Memoised, and not for its own sake: this function is threaded into renderLooks,
  // which is threaded into the list footer. As a plain arrow it got a new identity on
  // every render, which made the footer a different element TYPE to React — so
  // VirtualizedList unmounted and remounted the entire looks carousel, images and
  // all, on every heart tap. That was the visible hitch.
  const handleBuy = useCallback(async (url: string) => {
    const current = selectedItemRef.current;
    if (current) {
      trackEvent("buy_click", current.product_id, current.origin, {
        product_url: url,
        brand: current.brand,
        price: current.price,
      });
    }
    try {
      await WebBrowser.openBrowserAsync(url);
    } catch {
      Linking.openURL(url);
    }
  }, []);

  const finishModalClose = useCallback(() => {
    setSelectedItem(null);
  }, []);

  // Let the detail contents settle back before the native sheet leaves. The
  // distance is deliberately tiny so the gesture still feels owned by iOS.
  const handleModalClose = useCallback(() => {
    detailImageProgress.value = withTiming(0, {
      duration: reduceMotion ? 1 : 140,
      easing: Easing.in(Easing.cubic),
    });
    detailMetadataProgress.value = withTiming(
      0,
      {
        duration: reduceMotion ? 1 : 120,
        easing: Easing.in(Easing.cubic),
      },
      (finished) => {
        if (finished) runOnJS(finishModalClose)();
      },
    );
  }, [detailImageProgress, detailMetadataProgress, finishModalClose, reduceMotion]);

  // Render a single product card
  //
  // The card itself is a memoised component now (components/mart/MartProductCard).
  // This closure stays thin on purpose: everything it passes down is either a
  // primitive or one of the referentially-stable callbacks above, so a heart tap
  // re-renders one tile instead of every mounted tile in the grid.
  const renderItem = useCallback(
    ({ item, index }: { item: MartProduct; index: number }) => {
      const itemsInLastRow = filteredItems.length % 2 || 2;
      const isInLastRow = index >= filteredItems.length - itemsInLastRow;
      return (
        <MartProductCard
          item={item}
          index={index}
          animateEntrance={animateCardEntrances}
          isBookmarked={bookmarkedIds.has(item.product_id)}
          reaction={reactionsByProductId[item.product_id]}
          isReacting={reactingIds.has(item.product_id)}
          isInLastRow={isInLastRow}
          onPress={handleItemPress}
          onToggleBookmark={toggleBookmark}
          onReact={handleReaction}
        />
      );
    },
    [
      bookmarkedIds,
      animateCardEntrances,
      filteredItems.length,
      handleItemPress,
      handleReaction,
      reactingIds,
      reactionsByProductId,
      toggleBookmark,
    ],
  );

  // Looks retain their original horizontal card treatment, without a section heading.
  const renderLooks = useCallback(() => {
    if (showSaved || looks.length === 0) return null;
    return (
      <View className="mt-5 mb-2">
        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={{ gap: 12, paddingRight: 8 }}
        >
          {looks.map((look) => (
            <View
              key={look.product_id}
              style={{
                backgroundColor: colors.secondary,
                width: 248,
                borderRadius: 16,
                padding: 12,
              }}
            >
              <Text
                style={{ color: colors.foreground }}
                className="font-semibold"
                numberOfLines={1}
              >
                {look.name || "Look"}
              </Text>
              {look.taste_lane ? (
                <Text
                  style={{ color: colors.mutedForeground }}
                  className="text-xs mb-2"
                  numberOfLines={1}
                >
                  {look.taste_lane}
                </Text>
              ) : (
                <View className="mb-2" />
              )}
              <View className="flex-row flex-wrap gap-2">
                {look.items.slice(0, 4).map((piece) => (
                  <TouchableOpacity
                    key={piece.product_id}
                    onPress={() => handleBuy(piece.product_url)}
                    activeOpacity={0.7}
                    style={{ width: 104 }}
                    accessibilityRole="button"
                    accessibilityLabel={`${piece.title}, ${piece.brand}, ${piece.price}`}
                  >
                    <View
                      style={{ backgroundColor: colors.background }}
                      className="aspect-[3/4] rounded-xl overflow-hidden items-center justify-center"
                    >
                      {piece.image_url ? (
                        <MartImage
                          url={piece.image_url}
                          style={{ width: "100%", height: "100%" }}
                        />
                      ) : (
                        <ImageIcon
                          size={28}
                          color={colors.mutedForeground}
                          style={{ opacity: 0.3 }}
                        />
                      )}
                    </View>
                    <Text
                      style={{ color: colors.mutedForeground }}
                      className="text-[10px] mt-1"
                      numberOfLines={1}
                    >
                      {piece.brand}
                    </Text>
                    <Text
                      style={{ color: colors.foreground }}
                      className="text-xs"
                      numberOfLines={1}
                    >
                      {piece.price}
                    </Text>
                  </TouchableOpacity>
                ))}
              </View>
            </View>
          ))}
        </ScrollView>
      </View>
    );
  }, [colors, handleBuy, looks, showSaved]);

  // Footer component for infinite scroll loading / end-of-feed
  const renderFooter = useCallback(() => {
    if (showSaved) return null;
    if (isLoadingMore) {
      return (
        <>
          {renderLooks()}
          <View className="py-6 items-center">
            <HangerLoader size={20} color={colors.primary} />
            <Text style={{ color: colors.mutedForeground }} className="mt-2 text-sm">
              Loading more...
            </Text>
          </View>
        </>
      );
    }
    if (!hasMore && items.length > 0) {
      return (
        <>
          {renderLooks()}
          <View className="py-6 items-center">
            <Text style={{ color: colors.mutedForeground }} className="text-sm">
              You&apos;ve seen all recommendations
            </Text>
          </View>
        </>
      );
    }
    return renderLooks();
  }, [isLoadingMore, hasMore, items.length, colors, showSaved, renderLooks]);

  // Rendered to an ELEMENT, not handed over as a component type.
  //
  // ListFooterComponent={renderFooter} passes a FUNCTION, and React treats a new
  // function identity as a different element type — so any render that changed
  // renderFooter's identity tore down and rebuilt the whole looks carousel.
  // Stabilising handleBuy fixes today's cause; passing an element makes the whole
  // class of failure structurally impossible, including whatever gets added to
  // renderFooter's dependency array next year.
  const footerElement = useMemo(() => <>{renderFooter()}</>, [renderFooter]);

  // Header (mode banner + active filter count)
  const renderHeader = useCallback(
    () => (
      <View>
        {(isPullingToRefresh || isRefreshing) && (
          <View
            pointerEvents="none"
            style={{ position: "absolute", top: -76, left: 0, right: 0 }}
            className="items-center"
          >
            <HangerLoader size={56} color={colors.primary} accessibilityLabel="Refreshing Mart" />
          </View>
        )}

        {/* Keep Eura's editorial note visually subordinate to the products. The
            adjacent launcher is the durable entry point for written feedback now
            and Mart-aware voice later, without making the summary a chat bubble. */}
        <View className="mb-5">
          <View className="flex-row items-center gap-2 mb-2">
            <Text
              style={{ color: colors.primary, letterSpacing: 1.2 }}
              className="text-[11px] font-semibold"
            >
              EURA&apos;S EDIT
            </Text>
            <View style={{ height: 1, backgroundColor: colors.border }} className="flex-1" />
          </View>
          <Text style={{ color: colors.foreground }} className="text-sm leading-5 mb-3">
            {feedData?.drop_summary || feedData?.message || "Your Mart is ready."}
          </Text>
          <Pressable
            onPress={() => setShowFeedbackComposer(true)}
            onPressIn={() => {
              feedbackLauncherPress.value = withTiming(1, {
                duration: 90,
                easing: Easing.out(Easing.quad),
              });
            }}
            onPressOut={() => {
              feedbackLauncherPress.value = withTiming(0, {
                duration: 150,
                easing: Easing.out(Easing.quad),
              });
            }}
            accessibilityRole="button"
            accessibilityLabel="Guide Eura's next picks"
            accessibilityHint="Opens written feedback for your Mart"
            style={({ pressed }) => ({
              minHeight: 48,
              backgroundColor: pressed
                ? withAlpha(colors.primary, 0.1)
                : withAlpha(colors.primary, 0.045),
              borderColor: withAlpha(colors.primary, pressed ? 0.28 : 0.14),
              borderWidth: 1,
              borderRadius: 12,
            })}
            className="flex-row items-center px-3 gap-3"
          >
            <Animated.View style={feedbackLauncherOrbStyle}>
              <EuraOrbMark size={26} />
            </Animated.View>
            <Text style={{ color: colors.foreground }} className="flex-1 text-sm font-semibold">
              Guide Eura&apos;s next picks
            </Text>
            <ChevronRight size={18} color={colors.primary} />
          </Pressable>
        </View>

        {/* Active filter count */}
        {(filters.categories.length > 0 || filters.brands.length > 0) && (
          <View className="flex-row items-center justify-between mb-3">
            <Text style={{ color: colors.mutedForeground }} className="text-sm">
              {filteredItems.length} of {items.length} items
            </Text>
            <TouchableOpacity onPress={() => setFilters({ categories: [], brands: [] })}>
              <Text style={{ color: colors.primary }} className="text-sm font-medium">
                Clear filters
              </Text>
            </TouchableOpacity>
          </View>
        )}
      </View>
    ),
    [
      feedData,
      colors,
      filters,
      filteredItems.length,
      items.length,
      feedbackLauncherOrbStyle,
      feedbackLauncherPress,
      isPullingToRefresh,
      isRefreshing,
    ],
  );

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView edges={["top", "left", "right"]} className="flex-1">
        {/* Header */}
        <View
          style={{
            borderBottomWidth: 1,
            borderBottomColor: colors.border,
            position: "relative",
            overflow: "hidden",
          }}
          className="px-4 py-3"
        >
          <ConstellationBackdrop variant="martHeader" />

          <View className="flex-row items-center justify-between">
            <View className="w-10" />
            <Text
              accessibilityRole="header"
              style={{ color: colors.foreground }}
              className="font-display text-xl"
            >
              Mart
            </Text>
            <View className="w-10" />
          </View>

          {/* Feed / Saved toggle */}
          <View className="flex-row items-center justify-between mt-2">
            <View className="flex-row gap-3 relative">
              <TouchableOpacity
                onPress={() => handleMartTabChange(false)}
                className="pb-2"
                onLayout={(event) => handleMartTabLayout("forYou", event)}
                accessibilityRole="tab"
                accessibilityLabel="For You"
                accessibilityState={{ selected: !showSaved }}
              >
                <Text
                  style={{ color: showSaved ? colors.mutedForeground : colors.foreground }}
                  className="text-sm font-medium"
                >
                  For You
                </Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => handleMartTabChange(true)}
                className="pb-2"
                onLayout={(event) => handleMartTabLayout("saved", event)}
                accessibilityRole="tab"
                accessibilityLabel={`Saved${bookmarkedIds.size > 0 ? `, ${bookmarkedIds.size} items` : ""}`}
                accessibilityState={{ selected: showSaved }}
              >
                <Text
                  style={{ color: showSaved ? colors.foreground : colors.mutedForeground }}
                  className="text-sm font-medium"
                >
                  Saved{bookmarkedIds.size > 0 ? ` (${bookmarkedIds.size})` : ""}
                </Text>
              </TouchableOpacity>
              <Animated.View
                pointerEvents="none"
                style={[
                  {
                    position: "absolute",
                    bottom: 0,
                    height: 2,
                    borderRadius: 1,
                    backgroundColor: showSaved ? colors.cosmicPlum : colors.primary,
                  },
                  martTabIndicatorStyle,
                ]}
              />
            </View>
            <TouchableOpacity
              onPress={() => setShowMartInfo(true)}
              className="w-8 h-8 rounded-full items-center justify-center"
              accessibilityRole="button"
              accessibilityLabel="How to shape your Mart"
              hitSlop={8}
            >
              <Info size={18} color={colors.mutedForeground} />
            </TouchableOpacity>
          </View>
        </View>

        {/* Gap context banner — shown when navigating from OutfitLab gap hint */}
        {martGap && (
          <View
            style={{
              backgroundColor: colors.secondary,
              borderColor: colors.border,
              borderWidth: 1,
              marginHorizontal: 16,
              marginTop: 8,
            }}
            className="flex-row items-center justify-between p-3 rounded-xl"
          >
            <View className="flex-1 mr-2">
              <Text style={{ color: colors.foreground }} className="text-sm font-medium">
                💡 Looking for: {martGap.label}
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-xs mt-0.5">
                Try: {martGap.examples}
              </Text>
            </View>
            <TouchableOpacity
              onPress={() => setMartGap(null)}
              hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
              accessibilityRole="button"
              accessibilityLabel="Dismiss shopping suggestion"
            >
              <X size={16} color={colors.mutedForeground} />
            </TouchableOpacity>
          </View>
        )}

        <Animated.View style={[{ flex: 1 }, martContentStyle]}>
          {/* Loading State — also while Eura assembles the first drop in the background */}
          {isBuilding && !showSaved && <FirstMartBuildScreen />}

          {(isLoading || (showSaved && isSavedLoading)) && !isBuilding && <MartSkeleton />}

          {/* Error State */}
          {error && !isLoading && !showSaved && (
            <View className="flex-1 items-center justify-center px-4">
              <AlertCircle size={48} color={colors.destructive} />
              <Text style={{ color: colors.destructive }} className="mt-4 text-center">
                {error}
              </Text>
              <TouchableOpacity
                onPress={() => fetchFeed(false, true)}
                style={{ backgroundColor: colors.primary }}
                className="mt-4 px-6 py-3 rounded-full"
              >
                <Text style={{ color: colors.primaryForeground }} className="font-medium">
                  Retry
                </Text>
              </TouchableOpacity>
            </View>
          )}

          {/* Empty State */}
          {!isLoading &&
            !isBuilding &&
            !(showSaved && isSavedLoading) &&
            !error &&
            filteredItems.length === 0 && (
              <View className="flex-1 items-center justify-center px-4">
                <Heart size={48} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                <Text
                  style={{ color: colors.mutedForeground }}
                  className="text-center text-lg mt-4"
                >
                  {showSaved
                    ? "No saved items yet"
                    : items.length === 0
                      ? "No products available"
                      : "No products match your filters"}
                </Text>
                {showSaved ? (
                  <Text
                    style={{ color: colors.mutedForeground }}
                    className="text-center text-sm mt-2"
                  >
                    Tap the heart on any product to save it here
                  </Text>
                ) : items.length > 0 ? (
                  <TouchableOpacity
                    onPress={() => setFilters({ categories: [], brands: [] })}
                    style={{ backgroundColor: colors.primary }}
                    className="mt-4 px-6 py-3 rounded-full"
                  >
                    <Text style={{ color: colors.primaryForeground }} className="font-medium">
                      Clear Filters
                    </Text>
                  </TouchableOpacity>
                ) : null}
              </View>
            )}

          {/* Product Grid — FlatList with infinite scroll. The header is passed as an
            element so React never interprets a changing callback as a new component type. */}
          {!isLoading &&
            !isBuilding &&
            !(showSaved && isSavedLoading) &&
            !error &&
            filteredItems.length > 0 && (
              <FlatList
                style={{ flex: 1 }}
                data={filteredItems}
                renderItem={renderItem}
                // No index. Including it re-keyed every card after a removal, forcing a
                // remount of the rest of the grid — which is precisely what un-hearting in
                // the Saved view did. filteredItems dedupes so this stays unique.
                keyExtractor={martKeyExtractor}
                numColumns={2}
                columnWrapperStyle={{ justifyContent: "space-between" }}
                contentContainerStyle={{
                  paddingHorizontal: 16,
                  paddingTop: 16,
                  paddingBottom: 0,
                }}
                showsVerticalScrollIndicator={false}
                ListHeaderComponent={showSaved ? null : renderHeader()}
                ListFooterComponent={footerElement}
                onEndReached={showSaved ? undefined : loadNextPage}
                onEndReachedThreshold={0.5}
                // Batch tuning only. Deliberately NOT removeClippedSubviews: on iOS it
                // blanks cells when combined with a Reanimated Animated.View wrapping an
                // expo-image, which is exactly what MartProductCard is. initialNumToRender
                // is 10 rather than 6 because numColumns={2} makes 6 only three rows.
                initialNumToRender={10}
                maxToRenderPerBatch={6}
                windowSize={7}
                viewabilityConfig={viewabilityConfig}
                onViewableItemsChanged={onViewableItemsChanged}
                onScroll={handleFeedScroll}
                scrollEventThrottle={16}
                refreshControl={
                  <RefreshControl
                    refreshing={isRefreshing}
                    onRefresh={() => (showSaved ? fetchSavedItems() : fetchFeed(true, true))}
                    tintColor="transparent"
                    colors={["transparent"]}
                  />
                }
              />
            )}
        </Animated.View>

        {/* Written Eura entry point. This sheet intentionally owns the ordinary
            text control so the Mart feed itself can stay editorial. Voice can
            later join this surface without changing the launcher above. */}
        <Modal
          visible={showFeedbackComposer}
          transparent
          animationType="none"
          presentationStyle="overFullScreen"
          statusBarTranslucent
          onRequestClose={closeFeedbackComposer}
        >
          <KeyboardAvoidingView
            behavior={Platform.OS === "ios" ? "padding" : undefined}
            style={{ flex: 1, justifyContent: "flex-end" }}
          >
            <Animated.View
              pointerEvents="box-none"
              style={[
                {
                  position: "absolute",
                  top: 0,
                  right: 0,
                  bottom: 0,
                  left: 0,
                  backgroundColor: "rgba(20, 18, 14, 0.38)",
                },
                feedbackBackdropStyle,
              ]}
            >
              <Pressable
                onPress={closeFeedbackComposer}
                accessibilityRole="button"
                accessibilityLabel="Close written feedback"
                style={{ flex: 1 }}
              />
            </Animated.View>
            <Animated.View style={feedbackSheetStyle}>
              <SafeAreaView
                edges={[]}
                style={{
                  backgroundColor: colors.card,
                  borderTopLeftRadius: 22,
                  borderTopRightRadius: 22,
                  borderColor: colors.border,
                  borderWidth: 1,
                }}
              >
                <View style={{ paddingBottom: Math.max(insets.bottom, 20) }} className="px-5 pt-5">
                  <View className="flex-row items-center gap-3">
                    <EuraOrbMark size={30} />
                    <View className="flex-1">
                      <Text
                        accessibilityRole="header"
                        style={{ color: colors.foreground }}
                        className="text-lg font-semibold"
                      >
                        Tell Eura anything
                      </Text>
                      <Text
                        style={{ color: colors.mutedForeground }}
                        className="text-xs leading-4 mt-0.5"
                      >
                        She&apos;ll use it to shape future Mart picks.
                      </Text>
                    </View>
                    <TouchableOpacity
                      onPress={closeFeedbackComposer}
                      accessibilityRole="button"
                      accessibilityLabel="Close"
                      hitSlop={8}
                      className="w-9 h-9 items-center justify-center"
                    >
                      <X size={20} color={colors.mutedForeground} />
                    </TouchableOpacity>
                  </View>

                  <Animated.View
                    style={[
                      feedbackInteractionStyle,
                      {
                        borderWidth: 1,
                        borderColor:
                          feedbackStatus === "error" ? colors.destructive : colors.border,
                        backgroundColor: withAlpha(colors.foreground, 0.035),
                        borderRadius: 14,
                        paddingLeft: 13,
                        paddingRight: 7,
                        paddingVertical: 6,
                        marginTop: 16,
                      },
                    ]}
                    className="relative flex-row items-end gap-2"
                  >
                    <Animated.View
                      pointerEvents="none"
                      style={[
                        feedbackFocusStyle,
                        {
                          backgroundColor: withAlpha(colors.primary, 0.045),
                          borderWidth: 1,
                          borderColor: colors.primary,
                          borderRadius: 14,
                          position: "absolute",
                          top: -1,
                          right: -1,
                          bottom: -1,
                          left: -1,
                        },
                      ]}
                    />
                    <Animated.View
                      pointerEvents="none"
                      style={[
                        feedbackSuccessGlowStyle,
                        {
                          borderWidth: 2,
                          borderColor: colors.southernGold,
                          borderRadius: 14,
                          position: "absolute",
                          top: -1,
                          right: -1,
                          bottom: -1,
                          left: -1,
                        },
                      ]}
                    />
                    <TextInput
                      value={feedbackText}
                      onChangeText={handleFeedbackTextChange}
                      onFocus={() => setIsFeedbackFocused(true)}
                      onBlur={() => setIsFeedbackFocused(false)}
                      placeholder="Tell Eura anything…"
                      placeholderTextColor={colors.mutedForeground}
                      multiline
                      maxLength={500}
                      editable={!isSubmittingFeedback}
                      style={{
                        color: colors.foreground,
                        flex: 1,
                        paddingHorizontal: 0,
                        paddingTop: 8,
                        paddingBottom: 8,
                        minHeight: 44,
                        maxHeight: 112,
                        textAlignVertical: "top",
                      }}
                      accessibilityLabel="Tell Eura anything to shape your Mart"
                    />
                    <TouchableOpacity
                      onPress={handleFeedbackSubmit}
                      disabled={!feedbackText.trim() || isSubmittingFeedback}
                      style={{
                        backgroundColor:
                          feedbackStatus === "success"
                            ? colors.southernGold
                            : feedbackText.trim() && !isSubmittingFeedback
                              ? colors.foreground
                              : colors.muted,
                      }}
                      className="w-9 h-9 rounded-full items-center justify-center"
                      accessibilityRole="button"
                      accessibilityLabel="Send feedback"
                      accessibilityState={{
                        disabled: !feedbackText.trim() || isSubmittingFeedback,
                      }}
                    >
                      {isSubmittingFeedback ? (
                        <HangerLoader size={16} color={colors.background} />
                      ) : feedbackStatus === "success" ? (
                        <Check size={18} color={colors.southernGoldForeground} strokeWidth={3} />
                      ) : (
                        <Send
                          size={16}
                          color={feedbackText.trim() ? colors.background : colors.mutedForeground}
                        />
                      )}
                    </TouchableOpacity>
                  </Animated.View>

                  {feedbackStatus === "success" && feedbackReply ? (
                    <Animated.View
                      entering={FadeInDown.duration(280)}
                      exiting={FadeOut.duration(180)}
                      accessibilityRole="alert"
                      accessibilityLiveRegion="polite"
                      style={{
                        backgroundColor: withAlpha(colors.primary, 0.12),
                        borderColor: withAlpha(colors.primary, 0.32),
                        borderWidth: 1,
                      }}
                      className="mt-3 rounded-xl px-3 py-2.5 flex-row items-center gap-2"
                    >
                      <View
                        style={{ backgroundColor: colors.southernGold }}
                        className="w-6 h-6 rounded-full items-center justify-center"
                      >
                        <Check size={15} color={colors.southernGoldForeground} strokeWidth={3} />
                      </View>
                      <Text
                        style={{ color: colors.foreground }}
                        className="text-sm font-medium flex-1"
                      >
                        {feedbackReply}
                      </Text>
                    </Animated.View>
                  ) : null}
                  {feedbackStatus === "error" && feedbackError ? (
                    <Animated.View
                      entering={FadeInDown.duration(220)}
                      accessibilityRole="alert"
                      accessibilityLiveRegion="assertive"
                      style={{
                        backgroundColor: withAlpha(colors.destructive, 0.1),
                        borderColor: withAlpha(colors.destructive, 0.32),
                        borderWidth: 1,
                      }}
                      className="mt-3 rounded-xl px-3 py-2.5 flex-row items-center gap-2"
                    >
                      <AlertCircle size={17} color={colors.destructive} />
                      <Text style={{ color: colors.destructive }} className="text-sm flex-1">
                        {feedbackError}
                      </Text>
                    </Animated.View>
                  ) : null}
                </View>
              </SafeAreaView>
            </Animated.View>
          </KeyboardAvoidingView>
        </Modal>

        <Dialog
          visible={showMartIntro}
          onClose={() => setShowMartIntro(false)}
          title="Meet your Mart"
        >
          <View className="gap-4">
            <Text style={{ color: colors.popoverForeground }} className="text-base leading-6">
              Every day, Eura brings you eight pieces chosen for your taste. Like or pass on items,
              and tell her what you want next. She&apos;ll use your feedback to shape future drops.
            </Text>
            <TouchableOpacity
              onPress={() => setShowMartIntro(false)}
              style={{ backgroundColor: colors.primary }}
              className="items-center rounded-full px-5 py-3 mt-1"
              accessibilityRole="button"
              accessibilityLabel="Explore my Mart drop"
            >
              <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                Explore my drop
              </Text>
            </TouchableOpacity>
          </View>
        </Dialog>

        <Dialog
          visible={showMartInfo}
          onClose={() => setShowMartInfo(false)}
          title="How Mart works"
          showCloseButton
        >
          <View className="gap-4">
            <Text style={{ color: colors.popoverForeground }} className="text-base leading-6">
              Mart is your daily edit from Eura, not an endless shopping feed.
            </Text>
            <View className="gap-1">
              <Text style={{ color: colors.popoverForeground }} className="font-semibold">
                Eight pieces, chosen for you
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-sm leading-5">
                Eura considers your taste, preferences, and past feedback when building each drop.
              </Text>
            </View>
            <View className="gap-1">
              <Text style={{ color: colors.popoverForeground }} className="font-semibold">
                React to what she finds
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-sm leading-5">
                Like or pass on an item to refine your taste. Save anything you want to revisit.
              </Text>
            </View>
            <View className="gap-2">
              <Text style={{ color: colors.popoverForeground }} className="font-semibold">
                Tell Eura what&apos;s changing
              </Text>
              <View style={{ backgroundColor: colors.secondary }} className="p-4 rounded-xl gap-2">
                <Text style={{ color: colors.foreground }} className="text-sm">
                  “I&apos;m getting into running.”
                </Text>
                <Text style={{ color: colors.foreground }} className="text-sm">
                  “Show me more from [brand].”
                </Text>
                <Text style={{ color: colors.foreground }} className="text-sm">
                  “My next drop needs something for a wedding.”
                </Text>
              </View>
            </View>
            <View className="gap-1">
              <Text style={{ color: colors.popoverForeground }} className="font-semibold">
                Your next drops get sharper
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-sm leading-5">
                Eura applies what you tell her to future drops, adjusting what she finds as your
                taste and needs evolve.
              </Text>
            </View>
          </View>
        </Dialog>

        {/* Filter Dialog */}
        <Dialog
          visible={showFilterDialog}
          onClose={() => setShowFilterDialog(false)}
          title="Filter Products"
        >
          <FlatList
            data={[{ key: "filters" }]}
            renderItem={() => (
              <View>
                {/* Categories */}
                {availableCategories.length > 0 && (
                  <View className="mb-6">
                    <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                      Category
                    </Text>
                    <View className="flex-row flex-wrap gap-2">
                      {availableCategories.map((cat: string) => (
                        <TouchableOpacity
                          key={cat}
                          onPress={() => toggleFilter("categories", cat)}
                          style={{
                            backgroundColor: filters.categories.includes(cat)
                              ? colors.primary
                              : colors.secondary,
                          }}
                          className="px-4 py-2 rounded-full"
                        >
                          <Text
                            style={{
                              color: filters.categories.includes(cat)
                                ? colors.primaryForeground
                                : colors.foreground,
                            }}
                          >
                            {pluralize(cat).replace(/^\w/, (c: string) => c.toUpperCase())}
                          </Text>
                        </TouchableOpacity>
                      ))}
                    </View>
                  </View>
                )}

                {/* Brands */}
                {availableBrands.length > 0 && (
                  <View className="mb-6">
                    <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                      Brand
                    </Text>
                    <View className="flex-row flex-wrap gap-2">
                      {availableBrands.map((brand) => (
                        <TouchableOpacity
                          key={brand}
                          onPress={() => toggleFilter("brands", brand)}
                          style={{
                            backgroundColor: filters.brands.includes(brand)
                              ? colors.primary
                              : colors.secondary,
                          }}
                          className="px-4 py-2 rounded-full"
                        >
                          <Text
                            style={{
                              color: filters.brands.includes(brand)
                                ? colors.primaryForeground
                                : colors.foreground,
                            }}
                          >
                            {brand}
                          </Text>
                        </TouchableOpacity>
                      ))}
                    </View>
                  </View>
                )}

                {/* Actions */}
                <View className="flex-row gap-3">
                  <TouchableOpacity
                    onPress={() => setFilters({ categories: [], brands: [] })}
                    style={{ backgroundColor: colors.secondary }}
                    className="flex-1 p-4 rounded-xl items-center"
                  >
                    <Text style={{ color: colors.foreground }} className="font-semibold">
                      Clear All
                    </Text>
                  </TouchableOpacity>
                  <TouchableOpacity
                    onPress={() => setShowFilterDialog(false)}
                    style={{ backgroundColor: colors.primary }}
                    className="flex-1 p-4 rounded-xl items-center"
                  >
                    <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                      Apply
                    </Text>
                  </TouchableOpacity>
                </View>
              </View>
            )}
            style={{ maxHeight: 400 }}
            showsVerticalScrollIndicator={false}
          />
        </Dialog>

        {/* Item Detail Modal */}
        <Modal
          visible={!!selectedItem}
          animationType="slide"
          presentationStyle="pageSheet"
          onRequestClose={handleModalClose}
        >
          <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}>
            {/* Close button */}
            <View className="flex-row justify-end px-4 py-2">
              <TouchableOpacity onPress={handleModalClose}>
                <X size={24} color={colors.foreground} />
              </TouchableOpacity>
            </View>

            <View className="flex-1 px-4">
              {/* Large product image — flexes to the available sheet height so the
                  fixed detail layout works across screen sizes without scrolling. */}
              <Animated.View
                style={[{ backgroundColor: colors.secondary, minHeight: 0 }, detailImageStyle]}
                className="flex-1 rounded-2xl overflow-hidden mb-4 items-center justify-center"
              >
                {selectedItem?.image_url ? (
                  <MartImage
                    url={selectedItem.image_url}
                    style={{ width: "100%", height: "100%" }}
                  />
                ) : (
                  <ImageIcon size={64} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                )}

                {/* Bookmark heart in detail view */}
                {selectedItem && (
                  <Pressable
                    onPress={() => toggleBookmark(selectedItem)}
                    className="absolute top-3 right-3 w-10 h-10 rounded-full items-center justify-center"
                    style={{ backgroundColor: "rgba(0,0,0,0.35)" }}
                  >
                    <Heart
                      size={20}
                      color="#fff"
                      fill={bookmarkedIds.has(selectedItem.product_id) ? "#ef4444" : "transparent"}
                      strokeWidth={bookmarkedIds.has(selectedItem.product_id) ? 0 : 2}
                    />
                  </Pressable>
                )}
              </Animated.View>

              <Animated.View style={detailMetadataStyle}>
                {selectedItem && (
                  <View className="flex-row gap-2 mb-4">
                    {(["positive", "negative"] as const).map((signal) => {
                      const reaction = reactionsByProductId[selectedItem.product_id];
                      const isReacting = reactingIds.has(selectedItem.product_id);
                      const selected = reaction === signal;
                      const isPositive = signal === "positive";
                      return (
                        <Pressable
                          key={signal}
                          onPress={() => handleReaction(selectedItem, signal)}
                          disabled={isReacting || (!!reaction && !selected)}
                          className="flex-1 h-11 rounded-xl flex-row items-center justify-center gap-2"
                          style={{
                            backgroundColor: selected
                              ? isPositive
                                ? colors.primary
                                : colors.destructive
                              : colors.secondary,
                            borderWidth: selected ? 0 : 1,
                            borderColor: colors.border,
                          }}
                          accessibilityRole="button"
                          accessibilityLabel={
                            selected
                              ? "Undo this reaction"
                              : isPositive
                                ? "Show me more like this"
                                : "Mark this item not for me"
                          }
                          accessibilityState={{
                            disabled: isReacting || (!!reaction && !selected),
                            selected,
                          }}
                        >
                          {isPositive ? (
                            <ThumbsUp
                              size={16}
                              color={selected ? colors.primaryForeground : colors.foreground}
                              fill={selected ? colors.primaryForeground : "transparent"}
                            />
                          ) : (
                            <ThumbsDown
                              size={16}
                              color={selected ? "#fff" : colors.foreground}
                              fill={selected ? "#fff" : "transparent"}
                            />
                          )}
                          <Text
                            style={{
                              color: selected
                                ? isPositive
                                  ? colors.primaryForeground
                                  : "#fff"
                                : colors.foreground,
                            }}
                            className="text-sm font-semibold"
                          >
                            {isPositive ? "More like this" : "Not for me"}
                          </Text>
                        </Pressable>
                      );
                    })}
                  </View>
                )}

                {/* Brand / Title / Price */}
                <Text style={{ color: colors.mutedForeground }} className="text-sm">
                  {selectedItem?.brand}
                </Text>
                <Text style={{ color: colors.foreground }} className="text-xl font-semibold mt-1">
                  {selectedItem?.title}
                </Text>
                <Text style={{ color: colors.foreground }} className="text-lg font-bold mt-1">
                  {selectedItem?.price}
                </Text>

                {/* Gap info — composed from structured fields */}
                {FeatureFlags.ENABLE_MART_DETAIL_RATIONALE && selectedItem && (
                  <View
                    style={{ backgroundColor: colors.secondary }}
                    className="mt-4 p-4 rounded-xl flex-row items-center gap-2"
                  >
                    <Target size={18} color={colors.primary} />
                    <Text style={{ color: colors.foreground }} className="flex-1">
                      {getDetailText(selectedItem)}
                    </Text>
                  </View>
                )}

                {/* Starter Mode Section */}
                {FeatureFlags.ENABLE_MART_WARDROBE_ESSENTIAL &&
                  selectedItem?.mode === "starter" && (
                    <View
                      style={{ backgroundColor: colors.secondary }}
                      className="mt-4 p-4 rounded-xl"
                    >
                      <Text style={{ color: colors.foreground }} className="font-semibold mb-1">
                        Wardrobe Essential
                      </Text>
                      <Text style={{ color: colors.mutedForeground }}>
                        A foundation piece that goes with everything. Perfect for building a
                        versatile wardrobe.
                      </Text>
                    </View>
                  )}
              </Animated.View>
            </View>

            {/* Fixed Buy Button */}
            <View
              style={{
                backgroundColor: colors.background,
                borderTopWidth: 1,
                borderTopColor: colors.border,
              }}
              className="px-4 py-3"
            >
              {selectedItem?.product_url ? (
                <TouchableOpacity
                  onPress={() => handleBuy(selectedItem.product_url)}
                  style={{ backgroundColor: colors.primary }}
                  className="p-4 rounded-xl flex-row items-center justify-center gap-2"
                >
                  <ExternalLink size={18} color={colors.primaryForeground} />
                  <Text
                    style={{ color: colors.primaryForeground }}
                    className="font-semibold text-lg"
                  >
                    Buy from {selectedItem.brand}
                  </Text>
                </TouchableOpacity>
              ) : (
                <View
                  style={{ backgroundColor: colors.secondary }}
                  className="p-4 rounded-xl items-center"
                >
                  <Text style={{ color: colors.mutedForeground }} className="font-medium">
                    Unavailable
                  </Text>
                </View>
              )}
            </View>
          </SafeAreaView>
        </Modal>
      </SafeAreaView>
    </View>
  );
}
