import React, { useState, useEffect, useCallback, useRef } from "react";
import {
  View,
  Text,
  FlatList,
  TouchableOpacity,
  Pressable,
  ActivityIndicator,
  RefreshControl,
  Linking,
  Modal,
  AppState,
  ScrollView,
  TextInput,
  Alert,
} from "react-native";
import { Image } from "expo-image";
import { MartSkeleton } from "../components/Skeleton";
import { SafeAreaView } from "react-native-safe-area-context";
import {
  Menu,
  Filter,
  ExternalLink,
  AlertCircle,
  X,
  Target,
  ImageIcon,
  Heart,
  Plus,
  Search,
  ChevronLeft,
} from "lucide-react-native";
import Animated, { FadeIn } from "react-native-reanimated";
import * as WebBrowser from "expo-web-browser";

import { Dialog } from "../components/ui/Dialog";
import { useSidebar } from "../contexts/SidebarContext";
import { useTheme } from "../theme/ThemeContext";
import { martService } from "../services/api/mart.service";
import {
  MartProduct,
  MartFeedResponse,
  MartFilters,
  MartPairingItem,
  MartLook,
  Brand,
} from "../services/api/mart.types";
import { getAccessToken } from "../services/api";
import { API_BASE_URL } from "../services/api/config";
import { trackEvent, startAnalytics, stopAnalytics } from "../services/api/mart-analytics.service";

/** Module-level proxy state: disabled on first failure, re-enabled after cooldown. */
let proxyAvailable = true;
let proxyDisabledAt = 0;
const PROXY_COOLDOWN_MS = 5 * 60 * 1000; // Re-try proxy after 5 minutes

function isProxyAvailable(): boolean {
  if (proxyAvailable) return true;
  if (Date.now() - proxyDisabledAt > PROXY_COOLDOWN_MS) {
    proxyAvailable = true;
    return true;
  }
  return false;
}

/** Image component that tries backend proxy first, falls back to raw URL on error. */
function MartImage({ url, style, ...rest }: { url: string; style?: any; [key: string]: any }) {
  const [useProxy, setUseProxy] = useState(isProxyAvailable);
  const token = getAccessToken();
  // Only use proxy if token is available — avoids sending Bearer null
  const canProxy = useProxy && token != null;
  const src = canProxy ? `${API_BASE_URL}/mart/image-proxy?url=${encodeURIComponent(url)}` : url;

  return (
    <Image
      source={{
        uri: src,
        headers: canProxy ? { Authorization: `Bearer ${token}` } : undefined,
      }}
      style={style}
      contentFit="cover"
      cachePolicy="memory-disk"
      recyclingKey={url}
      transition={200}
      placeholder={{ blurhash: "L6PZfSi_.AyE_3t7t7R**0o#DgR4" }}
      onError={() => {
        if (useProxy) {
          proxyAvailable = false;
          proxyDisabledAt = Date.now();
          setUseProxy(false);
        }
      }}
      {...rest}
    />
  );
}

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

// Taste-first framing (converged feed): the badge/detail read Eura's own `rationale`
// and `origin`, not the retired closet-gap fields.
const ORIGIN_LABEL: Record<string, string> = {
  gap: "Rounds out your wardrobe",
  affinity: "Your taste",
  enhancement: "Level up",
};

function getBadgeText(item: MartProduct): string {
  if (item.rationale?.trim()) return item.rationale.trim();
  return ORIGIN_LABEL[item.origin ?? ""] ?? "Picked for you";
}

function getDetailText(item: MartProduct): string {
  if (item.rationale?.trim()) return item.rationale.trim();
  const cat = item.category || item.gap_category;
  if (cat) return `A ${cat} piece Eura picked for your taste.`;
  return "Eura picked this for your taste.";
}

export function MartScreen() {
  const { setSidebarVisible, setActiveScreen, martGap, setMartGap } = useSidebar();
  const { colors } = useTheme();

  // Feed state
  const [feedData, setFeedData] = useState<MartFeedResponse | null>(null);
  const [items, setItems] = useState<MartProduct[]>([]);
  const [looks, setLooks] = useState<MartLook[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // First-drop background build: the backend returns `building: true` with an empty drop
  // (the build is ~50s, past our HTTP timeout). Keep the skeleton up and poll until it lands.
  const [isBuilding, setIsBuilding] = useState(false);
  const buildPollRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const buildAttemptsRef = useRef(0);
  const fetchFeedRef = useRef<(showRefresh?: boolean) => void>(() => {});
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
  const [showSaved, setShowSaved] = useState(false);
  const [savedItems, setSavedItems] = useState<MartProduct[]>([]);
  const [isSavedLoading, setIsSavedLoading] = useState(false);

  // Filters
  const [showFilterDialog, setShowFilterDialog] = useState(false);
  const [filters, setFilters] = useState<MartFilters>({ categories: [], brands: [] });

  // Favorite brands
  const [favoriteBrands, setFavoriteBrands] = useState<Brand[]>([]);
  const [activeBrandFilter, setActiveBrandFilter] = useState<string | null>(null);
  const [showBrandPicker, setShowBrandPicker] = useState(false);
  const [brandSearchQuery, setBrandSearchQuery] = useState("");
  const [brandSearchResults, setBrandSearchResults] = useState<Brand[]>([]);
  const [isBrandSearching, setIsBrandSearching] = useState(false);
  const [allBrands, setAllBrands] = useState<Brand[]>([]);

  // Detail modal
  const [selectedItem, setSelectedItem] = useState<MartProduct | null>(null);
  const [isDetailLoading, setIsDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // Track when feed was last fetched to detect staleness
  const lastFetchTime = useRef<number>(0);
  const STALE_THRESHOLD_MS = 5 * 60 * 1000; // 5 minutes

  // Load bookmarked IDs on mount
  useEffect(() => {
    martService
      .getBookmarkIds()
      .then((ids) => setBookmarkedIds(new Set(ids)))
      .catch(() => {});
  }, []);

  // Fetch saved/bookmarked items from backend
  const fetchSavedItems = useCallback(async () => {
    setIsSavedLoading(true);
    try {
      const response = await martService.getBookmarks();
      setSavedItems(response);
    } catch (err) {
      console.error("Error fetching saved items:", err);
      setSavedItems([]);
    } finally {
      setIsSavedLoading(false);
    }
  }, []);

  // Fetch feed (page 1 or reset)
  const fetchFeed = useCallback(async (showRefresh = false) => {
    if (showRefresh) {
      setIsRefreshing(true);
    } else {
      setIsLoading(true);
    }
    setError(null);

    try {
      const response = await martService.getFeed(3, 1);
      setFeedData(response);
      setItems(response.items);
      setLooks(response.looks ?? []);
      pageRef.current = 1;
      setHasMore(response.has_more);
      hasMoreRef.current = response.has_more;
      lastFetchTime.current = Date.now();

      // Eura is still assembling the first drop — keep the skeleton and re-fetch shortly.
      setIsBuilding(!!response.building);
      if (response.building) {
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

  // Load favorite brands
  const fetchFavoriteBrands = useCallback(async () => {
    try {
      const brands = await martService.getFavoriteBrands();
      setFavoriteBrands(brands);
    } catch {
      // silent — non-critical
    }
  }, []);

  // Load all brands for picker (initial load)
  const fetchAllBrands = useCallback(async () => {
    try {
      const brands = await martService.searchBrands("");
      setAllBrands(brands);
    } catch {
      setAllBrands([]);
    }
  }, []);

  // Search brands with debounce + stale response guard
  const brandSearchTimeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  const brandSearchVersion = useRef(0);
  const handleBrandSearch = useCallback((query: string) => {
    setBrandSearchQuery(query);
    if (brandSearchTimeout.current) clearTimeout(brandSearchTimeout.current);
    if (!query.trim()) {
      brandSearchVersion.current++;
      setBrandSearchResults([]);
      setIsBrandSearching(false);
      return;
    }
    setIsBrandSearching(true);
    const version = ++brandSearchVersion.current;
    brandSearchTimeout.current = setTimeout(async () => {
      try {
        const results = await martService.searchBrands(query.trim());
        if (version === brandSearchVersion.current) {
          setBrandSearchResults(results);
        }
      } catch {
        if (version === brandSearchVersion.current) {
          setBrandSearchResults([]);
        }
      } finally {
        if (version === brandSearchVersion.current) {
          setIsBrandSearching(false);
        }
      }
    }, 300);
  }, []);

  // Toggle a brand favorite
  const toggleBrandFavorite = useCallback(
    async (brand: Brand) => {
      const isFav = favoriteBrands.some((b) => b.brand_id === brand.brand_id);
      const prevBrandFilter = activeBrandFilter;
      // Optimistic update
      if (isFav) {
        setFavoriteBrands((prev) => prev.filter((b) => b.brand_id !== brand.brand_id));
        // Clear active filter if removing the brand that's currently filtering
        if (activeBrandFilter === brand.name) {
          setActiveBrandFilter(null);
        }
      } else {
        setFavoriteBrands((prev) => [...prev, { ...brand, is_favorite: true }]);
      }
      // Update search results / all brands to reflect toggle
      const updateBrandList = (list: Brand[]) =>
        list.map((b) => (b.brand_id === brand.brand_id ? { ...b, is_favorite: !isFav } : b));
      setAllBrands(updateBrandList);
      setBrandSearchResults(updateBrandList);

      try {
        if (isFav) {
          await martService.removeFavoriteBrand(brand.brand_id);
        } else {
          await martService.addFavoriteBrand(brand.brand_id);
        }
        // Reload feed to apply brand bias
        fetchFeed(true);
      } catch (err: any) {
        // Revert all optimistic state on failure
        if (isFav) {
          setFavoriteBrands((prev) => [...prev, brand]);
          setActiveBrandFilter(prevBrandFilter);
        } else {
          setFavoriteBrands((prev) => prev.filter((b) => b.brand_id !== brand.brand_id));
        }
        // Revert search/all brand lists too
        const revertBrandList = (list: Brand[]) =>
          list.map((b) => (b.brand_id === brand.brand_id ? { ...b, is_favorite: isFav } : b));
        setAllBrands(revertBrandList);
        setBrandSearchResults(revertBrandList);

        const message = err?.message?.includes("limit")
          ? "You can only have up to 20 favorite brands"
          : isFav
            ? "Could not remove brand"
            : "Could not add brand";
        Alert.alert("Oops", message);
      }
    },
    [favoriteBrands, activeBrandFilter, fetchFeed],
  );

  // Open brand picker
  const openBrandPicker = useCallback(() => {
    setShowBrandPicker(true);
    setBrandSearchQuery("");
    setBrandSearchResults([]);
    fetchAllBrands();
  }, [fetchAllBrands]);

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
    setActiveScreen("Mart");
    fetchFeed();
    fetchFavoriteBrands();
    startAnalytics();
    return () => {
      stopAnalytics();
      if (buildPollRef.current) clearTimeout(buildPollRef.current); // don't poll after unmount
    };
  }, []);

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
          trackEvent("impression", item.product_id, item.gap_id, {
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
  const toggleBookmark = useCallback(
    async (item: MartProduct) => {
      const isBookmarked = bookmarkedIds.has(item.product_id);
      trackEvent(isBookmarked ? "unlike" : "like", item.product_id, item.gap_id);
      // Optimistic update
      setBookmarkedIds((prev) => {
        const next = new Set(prev);
        if (isBookmarked) {
          next.delete(item.product_id);
        } else {
          next.add(item.product_id);
        }
        return next;
      });
      // Remove from saved list instantly if un-hearting in saved view
      if (isBookmarked && showSaved) {
        setSavedItems((prev) => prev.filter((p) => p.product_id !== item.product_id));
      }
      try {
        if (isBookmarked) {
          await martService.removeBookmark(item.product_id);
        } else {
          await martService.addBookmark(item);
        }
      } catch {
        // Revert on failure
        setBookmarkedIds((prev) => {
          const next = new Set(prev);
          if (isBookmarked) {
            next.add(item.product_id);
          } else {
            next.delete(item.product_id);
          }
          return next;
        });
        if (isBookmarked && showSaved) {
          setSavedItems((prev) => [...prev, item]); // re-add on failure
        }
      }
    },
    [bookmarkedIds, showSaved],
  );

  // TODO: move filtering server-side when feed > ~100 items
  const applyFilters = (allItems: MartProduct[]): MartProduct[] => {
    let filtered = allItems;

    if (filters.categories.length > 0) {
      filtered = filtered.filter((item) => filters.categories.includes(item.gap_category || ""));
    }

    if (filters.brands.length > 0) {
      filtered = filtered.filter((item) => filters.brands.includes(item.brand));
    }

    // Active brand chip filter — show only items from selected brand
    if (activeBrandFilter) {
      filtered = filtered.filter(
        (item) => (item.brand || "").toLowerCase() === activeBrandFilter.toLowerCase(),
      );
    }

    return filtered;
  };

  const filteredItems = showSaved ? savedItems : applyFilters(items);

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

  // Item detail — fetch scoring and merge into existing item data
  const loadItemScoring = async (item: MartProduct) => {
    setIsDetailLoading(true);
    setDetailError(null);
    try {
      const scoring = await martService.getItemDetail(
        item.product_id,
        item.gap_id,
        item.gap_category,
      );
      // Merge scoring fields into the existing item
      setSelectedItem((prev) => (prev ? { ...prev, ...scoring } : prev));
    } catch (err: any) {
      console.error("Failed to load item detail:", err);
      setDetailError(err.message || "Failed to load integration details");
    } finally {
      setIsDetailLoading(false);
    }
  };

  const handleItemPress = async (item: MartProduct) => {
    trackEvent("card_click", item.product_id, item.gap_id, { mode: item.mode, brand: item.brand });
    trackEvent("modal_open", item.product_id, item.gap_id, { mode: item.mode });
    setSelectedItem(item);
    setDetailError(null);
    // No closet-integration scoring fetch — that /mart/feed/item path is retired by the
    // converged feed (mode is always "starter"). The detail modal renders Eura's rationale.
  };

  const retryDetail = async () => {
    if (!selectedItem) return;
    loadItemScoring(selectedItem);
  };

  // Buy action
  const handleBuy = async (url: string) => {
    if (selectedItem) {
      trackEvent("buy_click", selectedItem.product_id, selectedItem.gap_id, {
        product_url: url,
        brand: selectedItem.brand,
        price: selectedItem.price,
      });
    }
    try {
      await WebBrowser.openBrowserAsync(url);
    } catch {
      Linking.openURL(url);
    }
  };

  // Modal close
  const handleModalClose = useCallback(() => {
    setSelectedItem(null);
  }, []);

  // Render a single product card
  const renderItem = useCallback(
    ({ item, index }: { item: MartProduct; index: number }) => {
      const isBookmarked = bookmarkedIds.has(item.product_id);
      return (
        <Animated.View entering={FadeIn.delay(Math.min(index, 10) * 50)} className="w-[48%] mb-4">
          <TouchableOpacity
            onPress={() => handleItemPress(item)}
            activeOpacity={0.7}
            accessibilityRole="button"
            accessibilityLabel={`${item.title}, ${item.brand}, ${item.price}`}
            accessibilityHint="View product details"
          >
            {/* Image */}
            <View
              style={{ backgroundColor: colors.secondary }}
              className="aspect-[3/4] rounded-2xl items-center justify-center overflow-hidden"
            >
              {item.image_url ? (
                <MartImage url={item.image_url} style={{ width: "100%", height: "100%" }} />
              ) : (
                <ImageIcon size={48} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
              )}

              {/* Bookmark heart — top-right of image */}
              <Pressable
                onPress={(e) => {
                  e.stopPropagation?.();
                  toggleBookmark(item);
                }}
                className="absolute top-2 right-2 w-8 h-8 rounded-full items-center justify-center"
                style={{ backgroundColor: "rgba(0,0,0,0.35)" }}
                hitSlop={8}
                accessibilityRole="button"
                accessibilityLabel={
                  isBookmarked ? `Remove ${item.title} from saved` : `Save ${item.title}`
                }
              >
                <Heart
                  size={16}
                  color="#fff"
                  fill={isBookmarked ? "#ef4444" : "transparent"}
                  strokeWidth={isBookmarked ? 0 : 2}
                />
              </Pressable>
            </View>

            {/* Single badge — outfit unlock or gap label */}
            <View className="mt-2 flex-row items-center gap-1">
              <Target size={12} color={colors.primary} />
              <Text style={{ color: colors.primary }} className="text-xs flex-1" numberOfLines={1}>
                {getBadgeText(item)}
              </Text>
            </View>

            {/* Text info */}
            <Text style={{ color: colors.mutedForeground }} className="text-xs mt-1">
              {item.brand}
            </Text>
            <Text
              style={{ color: colors.foreground }}
              className="font-medium text-sm"
              numberOfLines={2}
            >
              {item.title}
            </Text>
            <Text style={{ color: colors.foreground }} className="font-semibold">
              {item.price}
            </Text>
          </TouchableOpacity>
        </Animated.View>
      );
    },
    [colors, bookmarkedIds, toggleBookmark],
  );

  // Footer component for infinite scroll loading / end-of-feed
  const renderFooter = useCallback(() => {
    if (showSaved) return null;
    if (isLoadingMore) {
      return (
        <View className="py-6 items-center">
          <ActivityIndicator size="small" color={colors.primary} />
          <Text style={{ color: colors.mutedForeground }} className="mt-2 text-sm">
            Loading more...
          </Text>
        </View>
      );
    }
    if (!hasMore && items.length > 0) {
      return (
        <View className="py-6 items-center">
          <Text style={{ color: colors.mutedForeground }} className="text-sm">
            You've seen all recommendations
          </Text>
        </View>
      );
    }
    return null;
  }, [isLoadingMore, hasMore, items.length, colors, showSaved]);

  // Header (mode banner + active filter count)
  const renderHeader = useCallback(
    () => (
      <>
        {/* Drop message — Eura's own line for this drop (converged feed) */}
        {feedData?.message ? (
          <View style={{ backgroundColor: colors.secondary }} className="p-3 rounded-xl mb-4">
            <Text style={{ color: colors.mutedForeground }} className="text-sm text-center">
              {feedData.message}
            </Text>
          </View>
        ) : null}

        {/* Looks Eura made for you — outfit containers (converged feed data.looks[]) */}
        {looks.length > 0 && (
          <View className="mb-5">
            <Text style={{ color: colors.foreground }} className="text-base font-semibold mb-2">
              Looks Eura made for you
            </Text>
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
        )}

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
      </>
    ),
    [feedData, colors, filters, filteredItems.length, items.length, looks, handleBuy],
  );

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView className="flex-1">
        {/* Header */}
        <View
          style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
          className="px-4 py-3"
        >
          <View className="flex-row items-center justify-between">
            <TouchableOpacity
              onPress={() => setSidebarVisible(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
              accessibilityRole="button"
              accessibilityLabel="Open navigation menu"
            >
              <Menu color={colors.foreground} size={24} />
            </TouchableOpacity>
            <Text
              accessibilityRole="header"
              style={{ color: colors.foreground }}
              className="text-xl font-semibold"
            >
              Eura Mart
            </Text>
            <TouchableOpacity
              onPress={() => setShowFilterDialog(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
              accessibilityRole="button"
              accessibilityLabel="Filter products"
            >
              <Filter color={colors.foreground} size={20} />
            </TouchableOpacity>
          </View>

          {/* Feed / Saved toggle */}
          <View className="flex-row mt-2 gap-3">
            <TouchableOpacity
              onPress={() => setShowSaved(false)}
              className="pb-2"
              style={{ borderBottomWidth: showSaved ? 0 : 2, borderBottomColor: colors.primary }}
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
              onPress={() => {
                setShowSaved(true);
                fetchSavedItems();
              }}
              className="pb-2"
              style={{ borderBottomWidth: showSaved ? 2 : 0, borderBottomColor: colors.primary }}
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
          </View>

          {/* Favorite brands chip row */}
          {!showSaved && (
            <ScrollView
              horizontal
              showsHorizontalScrollIndicator={false}
              style={{ marginTop: 8 }}
              contentContainerStyle={{ gap: 8, paddingRight: 8 }}
            >
              {favoriteBrands.map((brand) => {
                const isActive = activeBrandFilter === brand.name;
                return (
                  <TouchableOpacity
                    key={brand.brand_id}
                    onPress={() => setActiveBrandFilter(isActive ? null : brand.name)}
                    accessibilityRole="button"
                    accessibilityLabel={`Filter by ${brand.name}`}
                    accessibilityState={{ selected: isActive }}
                    style={{
                      backgroundColor: isActive ? colors.primary : colors.secondary,
                      paddingHorizontal: 14,
                      paddingVertical: 6,
                      borderRadius: 16,
                    }}
                  >
                    <Text
                      style={{
                        color: isActive ? colors.primaryForeground : colors.foreground,
                        fontSize: 13,
                        fontWeight: "500",
                      }}
                    >
                      {brand.name}
                    </Text>
                  </TouchableOpacity>
                );
              })}
              <TouchableOpacity
                onPress={openBrandPicker}
                accessibilityRole="button"
                accessibilityLabel="Add favorite brands"
                style={{
                  backgroundColor: colors.secondary,
                  paddingHorizontal: 12,
                  paddingVertical: 6,
                  borderRadius: 16,
                  flexDirection: "row",
                  alignItems: "center",
                  gap: 4,
                }}
              >
                <Plus size={14} color={colors.primary} />
                <Text style={{ color: colors.primary, fontSize: 13, fontWeight: "500" }}>
                  {favoriteBrands.length === 0 ? "Add Brands" : ""}
                </Text>
              </TouchableOpacity>
            </ScrollView>
          )}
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

        {/* Loading State — also while Eura assembles the first drop in the background */}
        {(isLoading || isBuilding || (showSaved && isSavedLoading)) && (
          <>
            {isBuilding && !showSaved && (
              <View className="px-4 pt-4 pb-1 flex-row items-center gap-2">
                <ActivityIndicator size="small" color={colors.primary} />
                <Text style={{ color: colors.mutedForeground }} className="text-sm">
                  {feedData?.message || "Eura is putting your drop together…"}
                </Text>
              </View>
            )}
            <MartSkeleton />
          </>
        )}

        {/* Error State */}
        {error && !isLoading && !showSaved && (
          <View className="flex-1 items-center justify-center px-4">
            <AlertCircle size={48} color={colors.destructive} />
            <Text style={{ color: colors.destructive }} className="mt-4 text-center">
              {error}
            </Text>
            <TouchableOpacity
              onPress={() => fetchFeed()}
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
              <Text style={{ color: colors.mutedForeground }} className="text-center text-lg mt-4">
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

        {/* Product Grid — FlatList with infinite scroll */}
        {!isLoading &&
          !isBuilding &&
          !(showSaved && isSavedLoading) &&
          !error &&
          filteredItems.length > 0 && (
            <FlatList
              data={filteredItems}
              renderItem={renderItem}
              keyExtractor={(item, index) => `${index}-${item.gap_id}-${item.product_id}`}
              numColumns={2}
              columnWrapperStyle={{ justifyContent: "space-between" }}
              contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 16, paddingBottom: 80 }}
              showsVerticalScrollIndicator={false}
              ListHeaderComponent={showSaved ? null : renderHeader}
              ListFooterComponent={renderFooter}
              onEndReached={showSaved ? undefined : loadNextPage}
              onEndReachedThreshold={0.5}
              viewabilityConfig={viewabilityConfig}
              onViewableItemsChanged={onViewableItemsChanged}
              refreshControl={
                <RefreshControl
                  refreshing={isRefreshing}
                  onRefresh={() => (showSaved ? fetchSavedItems() : fetchFeed(true))}
                  tintColor={colors.primary}
                />
              }
            />
          )}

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

        {/* Brand Picker Modal */}
        <Modal
          visible={showBrandPicker}
          animationType="slide"
          presentationStyle="pageSheet"
          onRequestClose={() => setShowBrandPicker(false)}
        >
          <SafeAreaView style={{ flex: 1, backgroundColor: colors.background }}>
            {/* Header */}
            <View
              style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
              className="px-4 py-3"
            >
              <View className="flex-row items-center justify-between">
                <TouchableOpacity onPress={() => setShowBrandPicker(false)}>
                  <ChevronLeft size={24} color={colors.foreground} />
                </TouchableOpacity>
                <Text style={{ color: colors.foreground }} className="text-lg font-semibold">
                  Favorite Brands
                </Text>
                <View style={{ width: 24 }} />
              </View>

              {/* Search bar */}
              <View
                style={{ backgroundColor: colors.secondary, borderRadius: 12, marginTop: 12 }}
                className="flex-row items-center px-3 py-2"
              >
                <Search size={16} color={colors.mutedForeground} />
                <TextInput
                  value={brandSearchQuery}
                  onChangeText={handleBrandSearch}
                  placeholder="Search brands..."
                  placeholderTextColor={colors.mutedForeground}
                  style={{ flex: 1, color: colors.foreground, marginLeft: 8, fontSize: 15 }}
                  autoCapitalize="none"
                  autoCorrect={false}
                />
                {brandSearchQuery.length > 0 && (
                  <TouchableOpacity onPress={() => handleBrandSearch("")}>
                    <X size={16} color={colors.mutedForeground} />
                  </TouchableOpacity>
                )}
              </View>
            </View>

            <FlatList
              data={[{ key: "brands" }]}
              renderItem={() => (
                <View className="px-4 py-4">
                  {/* Your Favorites */}
                  {favoriteBrands.length > 0 && !brandSearchQuery && (
                    <View className="mb-6">
                      <Text
                        style={{ color: colors.foreground }}
                        className="font-semibold text-base mb-3"
                      >
                        Your Favorites
                      </Text>
                      {favoriteBrands.map((brand) => (
                        <TouchableOpacity
                          key={brand.brand_id}
                          onPress={() => toggleBrandFavorite(brand)}
                          style={{ backgroundColor: colors.secondary }}
                          className="flex-row items-center justify-between p-3 rounded-xl mb-2"
                        >
                          <View>
                            <Text style={{ color: colors.foreground }} className="font-medium">
                              {brand.name}
                            </Text>
                          </View>
                          <Heart size={18} color="#ef4444" fill="#ef4444" />
                        </TouchableOpacity>
                      ))}
                    </View>
                  )}

                  {/* Search results */}
                  {brandSearchQuery ? (
                    <View>
                      <Text
                        style={{ color: colors.foreground }}
                        className="font-semibold text-base mb-3"
                      >
                        Results
                      </Text>
                      {isBrandSearching ? (
                        <ActivityIndicator
                          size="small"
                          color={colors.primary}
                          style={{ marginTop: 16 }}
                        />
                      ) : brandSearchResults.length === 0 ? (
                        <Text
                          style={{ color: colors.mutedForeground }}
                          className="text-center mt-4"
                        >
                          No brands found for "{brandSearchQuery}"
                        </Text>
                      ) : (
                        brandSearchResults.map((brand) => {
                          const isFav = favoriteBrands.some((b) => b.brand_id === brand.brand_id);
                          return (
                            <TouchableOpacity
                              key={brand.brand_id}
                              onPress={() => toggleBrandFavorite(brand)}
                              style={{ backgroundColor: colors.secondary }}
                              className="flex-row items-center justify-between p-3 rounded-xl mb-2"
                            >
                              <View>
                                <Text style={{ color: colors.foreground }} className="font-medium">
                                  {brand.name}
                                </Text>
                              </View>
                              <Heart
                                size={18}
                                color={isFav ? "#ef4444" : colors.mutedForeground}
                                fill={isFav ? "#ef4444" : "transparent"}
                              />
                            </TouchableOpacity>
                          );
                        })
                      )}
                    </View>
                  ) : (
                    /* All Brands */
                    <View>
                      <Text
                        style={{ color: colors.foreground }}
                        className="font-semibold text-base mb-3"
                      >
                        All Brands
                      </Text>
                      {allBrands.length === 0 ? (
                        <ActivityIndicator
                          size="small"
                          color={colors.primary}
                          style={{ marginTop: 16 }}
                        />
                      ) : (
                        allBrands.map((brand) => {
                          const isFav = favoriteBrands.some((b) => b.brand_id === brand.brand_id);
                          return (
                            <TouchableOpacity
                              key={brand.brand_id}
                              onPress={() => toggleBrandFavorite(brand)}
                              style={{ backgroundColor: colors.secondary }}
                              className="flex-row items-center justify-between p-3 rounded-xl mb-2"
                            >
                              <View>
                                <Text style={{ color: colors.foreground }} className="font-medium">
                                  {brand.name}
                                </Text>
                              </View>
                              <Heart
                                size={18}
                                color={isFav ? "#ef4444" : colors.mutedForeground}
                                fill={isFav ? "#ef4444" : "transparent"}
                              />
                            </TouchableOpacity>
                          );
                        })
                      )}
                    </View>
                  )}
                </View>
              )}
              showsVerticalScrollIndicator={false}
            />
          </SafeAreaView>
        </Modal>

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

            <FlatList
              data={[{ key: "detail" }]}
              renderItem={() => (
                <View className="px-4">
                  {/* Large product image */}
                  <View
                    style={{ backgroundColor: colors.secondary }}
                    className="aspect-[3/4] rounded-2xl overflow-hidden mb-4 items-center justify-center"
                  >
                    {selectedItem?.image_url ? (
                      <MartImage
                        url={selectedItem.image_url}
                        style={{ width: "100%", height: "100%" }}
                      />
                    ) : (
                      <ImageIcon
                        size={64}
                        color={colors.mutedForeground}
                        style={{ opacity: 0.3 }}
                      />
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
                          fill={
                            bookmarkedIds.has(selectedItem.product_id) ? "#ef4444" : "transparent"
                          }
                          strokeWidth={bookmarkedIds.has(selectedItem.product_id) ? 0 : 2}
                        />
                      </Pressable>
                    )}
                  </View>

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
                  {selectedItem && (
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

                  {/* Integration Score Section (gap mode) */}
                  {selectedItem?.mode === "gap" && (
                    <View className="mt-4">
                      {/* Loading state for integration details */}
                      {isDetailLoading && (
                        <View className="items-center py-6">
                          <ActivityIndicator size="small" color={colors.primary} />
                          <Text style={{ color: colors.mutedForeground }} className="mt-2 text-sm">
                            Analyzing closet integration...
                          </Text>
                        </View>
                      )}

                      {/* Error state for integration details */}
                      {detailError && !isDetailLoading && (
                        <View
                          style={{ backgroundColor: colors.secondary }}
                          className="p-4 rounded-xl items-center"
                        >
                          <AlertCircle size={24} color={colors.destructive} />
                          <Text
                            style={{ color: colors.destructive }}
                            className="mt-2 text-sm text-center"
                          >
                            {detailError}
                          </Text>
                          <TouchableOpacity
                            onPress={retryDetail}
                            style={{ backgroundColor: colors.primary }}
                            className="mt-3 px-4 py-2 rounded-full"
                          >
                            <Text
                              style={{ color: colors.primaryForeground }}
                              className="text-sm font-medium"
                            >
                              Retry
                            </Text>
                          </TouchableOpacity>
                        </View>
                      )}

                      {/* Integration score display */}
                      {!isDetailLoading &&
                        !detailError &&
                        selectedItem.integration_score !== null && (
                          <>
                            <Text
                              style={{ color: colors.foreground }}
                              className="text-lg font-semibold mb-2"
                            >
                              Closet Integration
                            </Text>

                            {/* Score bar */}
                            <View className="flex-row justify-between mb-1">
                              <Text style={{ color: colors.mutedForeground }}>
                                Integration Score
                              </Text>
                              <Text style={{ color: colors.foreground }} className="font-semibold">
                                {Math.round(selectedItem.integration_score * 100)}%
                              </Text>
                            </View>
                            <View
                              style={{
                                backgroundColor: colors.secondary,
                                height: 8,
                                borderRadius: 4,
                              }}
                            >
                              <View
                                style={{
                                  width: `${selectedItem.integration_score * 100}%`,
                                  height: "100%",
                                  borderRadius: 4,
                                  backgroundColor:
                                    selectedItem.integration_score >= 0.7
                                      ? "#16a34a"
                                      : selectedItem.integration_score >= 0.5
                                        ? "#ca8a04"
                                        : colors.destructive,
                                }}
                              />
                            </View>

                            {/* Verdict */}
                            {selectedItem.verdict && (
                              <Text
                                style={{ color: colors.mutedForeground }}
                                className="mt-2 text-sm italic"
                              >
                                {selectedItem.verdict}
                              </Text>
                            )}

                            {/* Viable outfits */}
                            {(selectedItem.viable_outfits ?? 0) > 0 && (
                              <Text
                                style={{ color: colors.mutedForeground }}
                                className="mt-1 text-sm"
                              >
                                Works with {selectedItem.viable_outfits} items in your closet
                              </Text>
                            )}

                            {/* Closet Item Pairings */}
                            {selectedItem.best_pairings.length > 0 &&
                              (() => {
                                // Extract real closet items (filter out hypothetical mart items)
                                const closetPartners: (MartPairingItem & {
                                  pairingScore: number;
                                })[] = [];
                                for (const pairing of selectedItem.best_pairings.slice(0, 3)) {
                                  const partners = (pairing.items || []).filter(
                                    (i) => i.id && i.id !== "HYPOTHETICAL",
                                  );
                                  for (const p of partners) {
                                    if (!closetPartners.some((cp) => cp.id === p.id)) {
                                      closetPartners.push({ ...p, pairingScore: pairing.score });
                                    }
                                  }
                                }
                                if (closetPartners.length === 0) return null;

                                return (
                                  <View className="mt-4">
                                    <Text
                                      style={{ color: colors.foreground }}
                                      className="font-semibold mb-2"
                                    >
                                      Pairs With Your Closet
                                    </Text>
                                    {closetPartners.map((partner) => {
                                      const imageUri = partner.id
                                        ? `${API_BASE_URL}/closet/items/${partner.id}/image`
                                        : null;
                                      const label = [
                                        partner.color
                                          ? partner.color.charAt(0).toUpperCase() +
                                            partner.color.slice(1)
                                          : null,
                                        partner.category
                                          ? partner.category.charAt(0).toUpperCase() +
                                            partner.category.slice(1)
                                          : null,
                                      ]
                                        .filter(Boolean)
                                        .join(" \u00b7 ");

                                      return (
                                        <View
                                          key={partner.id}
                                          style={{ backgroundColor: colors.secondary }}
                                          className="p-3 rounded-xl mb-2 flex-row items-center gap-3"
                                        >
                                          {/* Closet item thumbnail */}
                                          <View
                                            style={{
                                              width: 56,
                                              height: 56,
                                              borderRadius: 12,
                                              backgroundColor: colors.background,
                                              overflow: "hidden",
                                            }}
                                            className="items-center justify-center"
                                          >
                                            <ImageIcon
                                              size={24}
                                              color={colors.mutedForeground}
                                              style={{ opacity: 0.4, position: "absolute" }}
                                            />
                                            {imageUri && (
                                              <Image
                                                source={{
                                                  uri: imageUri,
                                                  ...(imageUri?.includes("s3.")
                                                    ? {}
                                                    : {
                                                        headers: {
                                                          Authorization: `Bearer ${getAccessToken()}`,
                                                        },
                                                      }),
                                                }}
                                                style={{ width: 56, height: 56 }}
                                                contentFit="cover"
                                                cachePolicy="memory-disk"
                                                recyclingKey={imageUri}
                                                transition={150}
                                              />
                                            )}
                                          </View>

                                          {/* Item info */}
                                          <View className="flex-1">
                                            <Text
                                              style={{ color: colors.foreground }}
                                              className="font-medium"
                                              numberOfLines={1}
                                            >
                                              {partner.name && partner.name !== "Unnamed Item"
                                                ? partner.name
                                                : partner.category || "Item"}
                                            </Text>
                                            {label ? (
                                              <Text
                                                style={{ color: colors.mutedForeground }}
                                                className="text-sm"
                                                numberOfLines={1}
                                              >
                                                {label}
                                              </Text>
                                            ) : null}
                                          </View>

                                          {/* Match score */}
                                          <View
                                            style={{
                                              backgroundColor: colors.primary + "20",
                                              paddingHorizontal: 10,
                                              paddingVertical: 4,
                                              borderRadius: 12,
                                            }}
                                          >
                                            <Text
                                              style={{ color: colors.primary }}
                                              className="text-sm font-semibold"
                                            >
                                              {Math.round((partner.pairingScore || 0) * 100)}%
                                            </Text>
                                          </View>
                                        </View>
                                      );
                                    })}
                                  </View>
                                );
                              })()}
                          </>
                        )}
                    </View>
                  )}

                  {/* Starter Mode Section */}
                  {selectedItem?.mode === "starter" && (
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

                  {/* Bottom spacing for buy button */}
                  <View className="h-24" />
                </View>
              )}
              showsVerticalScrollIndicator={false}
            />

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
