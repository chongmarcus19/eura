import React, { useState, useEffect, useCallback, useMemo } from "react";
import {
  View,
  Text,
  ScrollView,
  TouchableOpacity,
  Pressable,
  TextInput,
  ActivityIndicator,
  RefreshControl,
  Alert,
  KeyboardAvoidingView,
  Platform,
} from "react-native";
import { Image } from "expo-image";
import { ClosetSkeleton } from "../components/Skeleton";
import { SafeAreaView } from "react-native-safe-area-context";
import { useRoute, useFocusEffect } from "@react-navigation/native";
import {
  Menu,
  Filter,
  Heart,
  Plus,
  ChevronDown,
  X,
  Camera,
  AlertCircle,
  ImageIcon,
} from "lucide-react-native";
import Animated, { FadeIn, FadeInDown, FadeOutUp } from "react-native-reanimated";
import * as ImagePicker from "expo-image-picker";
import { Button } from "../components/ui/Button";
import { Dialog } from "../components/ui/Dialog";
import { useSidebar } from "../navigation/RootNavigator";
import { useTheme } from "../theme/ThemeContext";
import { closetService } from "../services/api/closet.service";
import { ClothingItem } from "../services/api/types";
import { getAccessToken } from "../services/api";

export function ClosetScreen() {
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const { colors, colorScheme } = useTheme();
  const route = useRoute();
  const routeParams = route.params as { sortBy?: string } | undefined;
  const [activeTab, setActiveTab] = useState("all");
  const [sortBy, setSortBy] = useState("recent");
  const [showFilterDialog, setShowFilterDialog] = useState(false);
  const [showSortDropdown, setShowSortDropdown] = useState(false);
  const [showAddDialog, setShowAddDialog] = useState(false);

  // API state
  const [items, setItems] = useState<ClothingItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isAddingItem, setIsAddingItem] = useState(false);

  const [filterOptions, setFilterOptions] = useState({
    categories: [] as string[],
    colors: [] as string[],
    season: "",
    favoritesOnly: false,
  });
  const [selectedImage, setSelectedImage] = useState<string | null>(null);
  const [showItemDetailDialog, setShowItemDetailDialog] = useState(false);
  const [selectedItem, setSelectedItem] = useState<ClothingItem | null>(null);
  const [isDeletingItem, setIsDeletingItem] = useState(false);
  const [isEditingItem, setIsEditingItem] = useState(false);
  const [isSavingEdit, setIsSavingEdit] = useState(false);
  const [editedItem, setEditedItem] = useState<{
    name: string;
    category: string;
    color: string;
  } | null>(null);

  // Camera and gallery handlers
  const handleTakePhoto = async () => {
    const { status } = await ImagePicker.requestCameraPermissionsAsync();
    if (status !== "granted") {
      Alert.alert("Permission Required", "Camera permission is needed to take photos.");
      return;
    }

    const result = await ImagePicker.launchCameraAsync({
      mediaTypes: ["images"],
      allowsEditing: true,
      aspect: [4, 5],
      quality: 0.95,
    });

    if (!result.canceled && result.assets[0]) {
      setSelectedImage(result.assets[0].uri);
    }
  };

  const handlePickImage = async () => {
    const { status } = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (status !== "granted") {
      Alert.alert("Permission Required", "Photo library permission is needed to select images.");
      return;
    }

    const result = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ["images"],
      allowsEditing: true,
      aspect: [4, 5],
      quality: 0.8,
    });

    if (!result.canceled && result.assets[0]) {
      setSelectedImage(result.assets[0].uri);
    }
  };

  const showImageOptions = () => {
    Alert.alert("Add Photo", "Choose how to add a photo of your item", [
      { text: "Take Photo", onPress: handleTakePhoto },
      { text: "Choose from Library", onPress: handlePickImage },
      { text: "Cancel", style: "cancel" },
    ]);
  };

  // Fetch items from API
  const fetchItems = useCallback(
    async (showRefresh = false) => {
      if (showRefresh) {
        setIsRefreshing(true);
      } else {
        setIsLoading(true);
      }
      setError(null);

      try {
        const response = await closetService.getItems({
          category: activeTab !== "all" ? activeTab : undefined,
          limit: 100,
        });
        setItems(response.items);
      } catch (err: any) {
        console.error("Error fetching closet items:", err);
        setError(err.message || "Failed to load closet items");
      } finally {
        setIsLoading(false);
        setIsRefreshing(false);
      }
    },
    [activeTab],
  );

  // Apply sort from navigation params (e.g., "View" from add mode pill)
  useEffect(() => {
    if (routeParams?.sortBy) {
      setSortBy(routeParams.sortBy);
    }
  }, [routeParams?.sortBy]);

  // Refetch every time the Closet tab gains focus (handles nav from add mode pill, etc.)
  useFocusEffect(
    useCallback(() => {
      setActiveScreen("Closet");
      fetchItems();
    }, [fetchItems]),
  );

  // Refetch when tab changes
  useEffect(() => {
    fetchItems();
  }, [activeTab]);

  const tabs = [
    { value: "all", label: "All" },
    { value: "tops", label: "Tops" },
    { value: "dresses", label: "Dresses" },
    { value: "bottoms", label: "Bottoms" },
    { value: "outerwear", label: "Outerwear" },
    { value: "accessories", label: "Accessories" },
  ];

  const sortOptions = [
    { value: "recent", label: "Recently Worn" },
    { value: "newest", label: "Newest Added" },
    { value: "recommended", label: "Recommended" },
    { value: "seasonal", label: "Seasonal" },
    { value: "color", label: "By Color" },
  ];

  const applyFilters = (clothingItems: ClothingItem[]) => {
    let filtered = clothingItems;

    // Filter by selected categories from filter modal
    // Note: The activeTab is already handled by the API fetch, so we only apply
    // additional filters here if the modal filters are active
    if (filterOptions.categories.length > 0) {
      filtered = filtered.filter((item) =>
        filterOptions.categories.some((cat) => item.category.toLowerCase() === cat.toLowerCase()),
      );
    }

    // Filter by selected colors (case-insensitive comparison, works with capitalized display)
    if (filterOptions.colors.length > 0) {
      filtered = filtered.filter((item) =>
        filterOptions.colors.some((col) => item.color.toLowerCase() === col.toLowerCase()),
      );
    }

    // Filter by favorites
    if (filterOptions.favoritesOnly) {
      filtered = filtered.filter((item) => item.isFavorite);
    }

    // Sort items
    switch (sortBy) {
      case "recent":
        filtered = filtered.sort(
          (a, b) =>
            new Date(b.lastWornDate || 0).getTime() - new Date(a.lastWornDate || 0).getTime(),
        );
        break;
      case "newest":
        filtered = filtered.sort(
          (a, b) => new Date(b.createdAt || 0).getTime() - new Date(a.createdAt || 0).getTime(),
        );
        break;
      case "color":
        filtered = filtered.sort((a, b) => a.color.localeCompare(b.color));
        break;
      default:
        break;
    }

    return filtered;
  };

  const filteredItems = useMemo(
    () => applyFilters(items),
    [items, filterOptions, sortBy, activeTab],
  );

  const toggleFavorite = async (itemId: string) => {
    try {
      const updatedItem = await closetService.toggleFavorite(itemId);
      setItems((prevItems) => prevItems.map((item) => (item.id === itemId ? updatedItem : item)));
    } catch (err: any) {
      console.error("Error toggling favorite:", err);
      // Optionally show an error toast
    }
  };

  const handleItemPress = (item: ClothingItem) => {
    const displayName = (item as any).display_name || item.name;
    const editData = { name: displayName, category: item.category, color: item.color };

    setSelectedItem(item);
    setEditedItem(editData);
    setIsEditingItem(false);
    setShowItemDetailDialog(true);
  };

  const handleSaveEdit = async () => {
    if (!selectedItem || !editedItem) return;

    setIsSavingEdit(true);
    try {
      const updatedItem = await closetService.updateItem(selectedItem.id, {
        name: editedItem.name,
        category: editedItem.category,
        color: editedItem.color,
      });
      setItems((prevItems) =>
        prevItems.map((item) => (item.id === selectedItem.id ? updatedItem : item)),
      );
      setSelectedItem(updatedItem);
      setIsEditingItem(false);
      Alert.alert("Success", "Item updated successfully");
    } catch (err: any) {
      console.error("Error updating item:", err);
      Alert.alert("Error", "Failed to update item");
    } finally {
      setIsSavingEdit(false);
    }
  };

  const handleDeleteItem = async () => {
    if (!selectedItem) return;

    Alert.alert("Delete Item", `Are you sure you want to delete "${selectedItem.name}"?`, [
      { text: "Cancel", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: async () => {
          setIsDeletingItem(true);
          try {
            await closetService.deleteItem(selectedItem.id);
            setShowItemDetailDialog(false);
            setSelectedItem(null);
            await fetchItems();
          } catch (err: any) {
            console.error("Error deleting item:", err);
            Alert.alert("Error", "Failed to delete item");
          } finally {
            setIsDeletingItem(false);
          }
        },
      },
    ]);
  };

  const handleAddItem = async () => {
    if (!selectedImage) {
      Alert.alert("No Image", "Please select or take a photo first.");
      return;
    }

    setIsAddingItem(true);
    try {
      // Convert image to base64
      const response = await fetch(selectedImage);
      const blob = await response.blob();
      const reader = new FileReader();

      const imageBase64 = await new Promise<string>((resolve, reject) => {
        reader.onloadend = () => {
          const base64data = reader.result as string;
          // Remove data URL prefix if present
          const base64 = base64data.split(",")[1] || base64data;
          resolve(base64);
        };
        reader.onerror = reject;
        reader.readAsDataURL(blob);
      });

      // Call AI analysis endpoint
      const result = await closetService.analyzeAndAddItems(imageBase64);

      // Add all detected items to the list
      if (result.items && result.items.length > 0) {
        setItems((prevItems) => [...result.items, ...prevItems]);
        setShowAddDialog(false);
        setSelectedImage(null);

        Alert.alert(
          "Success!",
          `Added ${result.count} item${result.count > 1 ? "s" : ""} to your closet.\n\n${result.message}`,
          [{ text: "OK" }],
        );
      } else {
        Alert.alert(
          "No Items Detected",
          "Could not detect any clothing items in this photo. Please try another photo with clear clothing items.",
          [{ text: "Try Again" }],
        );
      }
    } catch (err: any) {
      console.error("Error analyzing and adding items:", err);
      const errorMessage = err.response?.data?.detail || err.message || "Failed to analyze image";
      Alert.alert("Error", errorMessage);
    } finally {
      setIsAddingItem(false);
    }
  };

  const toggleFilterOption = (type: "categories" | "colors", value: string) => {
    setFilterOptions((prev) => {
      const current = prev[type] as string[];
      const updated = current.includes(value)
        ? current.filter((v) => v !== value)
        : [...current, value];
      return { ...prev, [type]: updated };
    });
  };

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <SafeAreaView className="flex-1">
        {/* Header */}
        <View
          style={{ borderBottomWidth: 1, borderBottomColor: colors.border }}
          className="px-4 py-3"
        >
          <View className="flex-row items-center justify-between mb-4">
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
              Closet
            </Text>
            <TouchableOpacity
              onPress={() => setShowFilterDialog(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
              accessibilityRole="button"
              accessibilityLabel="Filter items"
            >
              <Filter color={colors.foreground} size={20} />
            </TouchableOpacity>
          </View>

          {/* Tabs */}
          <ScrollView horizontal showsHorizontalScrollIndicator={false} className="mb-4">
            <View className="flex-row gap-2">
              {tabs.map((tab) => (
                <TouchableOpacity
                  key={tab.value}
                  onPress={() => {
                    setActiveTab(tab.value);
                    // When clicking a category tab, apply it as a filter
                    if (tab.value !== "all") {
                      setFilterOptions((prev) => ({
                        ...prev,
                        categories: prev.categories.includes(tab.value)
                          ? prev.categories.filter((c) => c !== tab.value)
                          : [tab.value],
                      }));
                    } else {
                      // Clear category filters when clicking 'All'
                      setFilterOptions((prev) => ({
                        ...prev,
                        categories: [],
                      }));
                    }
                  }}
                  accessibilityRole="tab"
                  accessibilityLabel={tab.label}
                  accessibilityState={{ selected: activeTab === tab.value }}
                  style={{
                    backgroundColor: activeTab === tab.value ? colors.primary : colors.secondary,
                  }}
                  className="px-5 py-2.5 rounded-full"
                >
                  <Text
                    style={{
                      color: activeTab === tab.value ? colors.primaryForeground : colors.foreground,
                    }}
                    className="font-medium"
                  >
                    {tab.label}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
          </ScrollView>

          {/* Sort Dropdown */}
          <View className="relative">
            <TouchableOpacity
              onPress={() => setShowSortDropdown(!showSortDropdown)}
              accessibilityRole="button"
              accessibilityLabel={`Sort by ${sortOptions.find((opt) => opt.value === sortBy)?.label || "Sort by"}`}
              accessibilityHint="Opens sort options"
              style={{
                backgroundColor: colors.card,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="p-4 rounded-xl flex-row items-center justify-between"
            >
              <Text style={{ color: colors.foreground }}>
                {sortOptions.find((opt) => opt.value === sortBy)?.label || "Sort by"}
              </Text>
              <ChevronDown size={20} color={colors.foreground} />
            </TouchableOpacity>

            {showSortDropdown && (
              <Animated.View
                entering={FadeInDown.duration(200)}
                exiting={FadeOutUp.duration(200)}
                style={{
                  backgroundColor: colors.card,
                  borderWidth: 1,
                  borderColor: colors.border,
                }}
                className="absolute top-full left-0 right-0 mt-2 rounded-xl shadow-lg z-50 overflow-hidden"
              >
                {sortOptions.map((option) => (
                  <TouchableOpacity
                    key={option.value}
                    onPress={() => {
                      setSortBy(option.value);
                      setShowSortDropdown(false);
                    }}
                    accessibilityRole="menuitem"
                    accessibilityLabel={option.label}
                    accessibilityState={{ selected: sortBy === option.value }}
                    style={{
                      backgroundColor: sortBy === option.value ? colors.secondary : "transparent",
                    }}
                    className="p-4 border-b border-border"
                  >
                    <Text
                      style={{
                        color: sortBy === option.value ? colors.primary : colors.foreground,
                      }}
                      className="font-medium"
                    >
                      {option.label}
                    </Text>
                  </TouchableOpacity>
                ))}
              </Animated.View>
            )}
          </View>
        </View>

        {/* Grid */}
        <ScrollView
          className="flex-1 px-4 pt-4 pb-20"
          showsVerticalScrollIndicator={false}
          scrollEventThrottle={16}
          onScrollBeginDrag={() => setShowSortDropdown(false)}
          refreshControl={
            <RefreshControl
              refreshing={isRefreshing}
              onRefresh={() => fetchItems(true)}
              tintColor={colors.primary}
            />
          }
        >
          {/* Loading State */}
          {isLoading && <ClosetSkeleton />}

          {/* Error State */}
          {error && !isLoading && (
            <View className="flex-1 items-center justify-center py-20">
              <AlertCircle size={48} color={colors.destructive} />
              <Text style={{ color: colors.destructive }} className="mt-4 text-center">
                {error}
              </Text>
              <TouchableOpacity
                onPress={() => fetchItems()}
                style={{ backgroundColor: colors.primary }}
                className="mt-4 px-6 py-3 rounded-full"
                accessibilityRole="button"
                accessibilityLabel="Retry loading closet items"
              >
                <Text style={{ color: colors.primaryForeground }} className="font-medium">
                  Retry
                </Text>
              </TouchableOpacity>
            </View>
          )}

          {/* Empty State */}
          {!isLoading && !error && filteredItems.length === 0 && (
            <View className="flex-1 items-center justify-center py-20">
              <Text style={{ color: colors.mutedForeground }} className="text-center text-lg">
                No items found
              </Text>
              <Text style={{ color: colors.mutedForeground }} className="text-center mt-2">
                Add your first item to get started!
              </Text>
            </View>
          )}

          {/* Items Grid */}
          {!isLoading && !error && (
            <View className="flex-row flex-wrap justify-between">
              {filteredItems.map((item, index) => (
                <Animated.View
                  key={item.id}
                  entering={index < 10 ? FadeIn.delay(index * 50) : FadeIn}
                  className="w-[48%] mb-4"
                >
                  <TouchableOpacity
                    onPress={() => handleItemPress(item)}
                    activeOpacity={0.7}
                    accessibilityRole="button"
                    accessibilityLabel={`${item.name}, ${item.color}`}
                    accessibilityHint="View item details"
                  >
                    <View
                      style={{ backgroundColor: colors.secondary }}
                      className="aspect-[4/5] rounded-2xl items-center justify-center overflow-hidden"
                    >
                      {item.imageUrl ? (
                        <Image
                          source={{
                            uri: item.imageUrl,
                            ...(item.imageUrl?.includes("s3.")
                              ? {}
                              : { headers: { Authorization: `Bearer ${getAccessToken()}` } }),
                          }}
                          style={{ width: "100%", height: "100%" }}
                          contentFit="cover"
                        />
                      ) : (
                        <>
                          <ImageIcon
                            size={48}
                            color={colors.mutedForeground}
                            style={{ opacity: 0.3 }}
                          />
                          <Text
                            style={{ color: colors.mutedForeground }}
                            className="text-center px-2 opacity-40 mt-2"
                          >
                            {item.name.charAt(0).toUpperCase() + item.name.slice(1)}
                          </Text>
                        </>
                      )}
                    </View>
                  </TouchableOpacity>
                  <Pressable
                    onPress={() => toggleFavorite(item.id)}
                    style={{ backgroundColor: colors.card }}
                    className="absolute top-3 right-3 p-2 rounded-full shadow-sm"
                    accessibilityRole="button"
                    accessibilityLabel={
                      item.isFavorite
                        ? `Remove ${item.name} from favorites`
                        : `Add ${item.name} to favorites`
                    }
                  >
                    <Heart
                      size={16}
                      color={item.isFavorite ? colors.primary : colors.foreground}
                      fill={item.isFavorite ? colors.primary : "transparent"}
                    />
                  </Pressable>
                  <View className="mt-2">
                    <Text style={{ color: colors.foreground }} className="font-medium">
                      {item.name.charAt(0).toUpperCase() + item.name.slice(1)}
                    </Text>
                    <Text style={{ color: colors.mutedForeground }} className="text-sm">
                      {item.color.charAt(0).toUpperCase() + item.color.slice(1)}
                    </Text>
                  </View>
                </Animated.View>
              ))}
            </View>
          )}
        </ScrollView>

        {/* Floating Add Button */}
        <Animated.View entering={FadeIn.delay(300)} className="absolute bottom-6 right-6">
          <TouchableOpacity
            onPress={() => setShowAddDialog(true)}
            style={{ backgroundColor: colors.primary }}
            className="w-14 h-14 rounded-full items-center justify-center shadow-lg"
            accessibilityRole="button"
            accessibilityLabel="Add item to closet"
          >
            <Plus size={24} color={colors.primaryForeground} />
          </TouchableOpacity>
        </Animated.View>

        {/* Filter Dialog */}
        <Dialog
          visible={showFilterDialog}
          onClose={() => setShowFilterDialog(false)}
          title="Filter Items"
          showCloseButton={true}
        >
          <ScrollView className="max-h-96" showsVerticalScrollIndicator={false}>
            {/* Categories */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                Categories
              </Text>
              <View className="flex-row flex-wrap gap-2">
                {["tops", "dresses", "bottoms", "outerwear", "accessories"].map((cat) => (
                  <TouchableOpacity
                    key={cat}
                    onPress={() => toggleFilterOption("categories", cat)}
                    accessibilityRole="checkbox"
                    accessibilityLabel={cat.charAt(0).toUpperCase() + cat.slice(1)}
                    accessibilityState={{ checked: filterOptions.categories.includes(cat) }}
                    style={{
                      backgroundColor: filterOptions.categories.includes(cat)
                        ? colors.primary
                        : colors.secondary,
                    }}
                    className="px-4 py-2 rounded-full"
                  >
                    <Text
                      style={{
                        color: filterOptions.categories.includes(cat)
                          ? colors.primaryForeground
                          : colors.foreground,
                      }}
                    >
                      {cat.charAt(0).toUpperCase() + cat.slice(1)}
                    </Text>
                  </TouchableOpacity>
                ))}
              </View>
            </View>

            {/* Colors */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">
                Colors
              </Text>
              <View className="flex-row flex-wrap gap-2">
                {["Black", "White", "Blue", "Pink", "Brown", "Beige", "Gray"].map((col) => (
                  <TouchableOpacity
                    key={col}
                    onPress={() => toggleFilterOption("colors", col)}
                    accessibilityRole="checkbox"
                    accessibilityLabel={col}
                    accessibilityState={{ checked: filterOptions.colors.includes(col) }}
                    style={{
                      backgroundColor: filterOptions.colors.includes(col)
                        ? colors.primary
                        : colors.secondary,
                    }}
                    className="px-4 py-2 rounded-full"
                  >
                    <Text
                      style={{
                        color: filterOptions.colors.includes(col)
                          ? colors.primaryForeground
                          : colors.foreground,
                      }}
                    >
                      {col}
                    </Text>
                  </TouchableOpacity>
                ))}
              </View>
            </View>

            {/* Favorites */}
            <View className="mb-6">
              <TouchableOpacity
                onPress={() =>
                  setFilterOptions((prev) => ({ ...prev, favoritesOnly: !prev.favoritesOnly }))
                }
                accessibilityRole="checkbox"
                accessibilityLabel="Favorites only"
                accessibilityState={{ checked: filterOptions.favoritesOnly }}
                style={{
                  backgroundColor: filterOptions.favoritesOnly ? colors.primary : colors.secondary,
                }}
                className="p-4 rounded-xl flex-row items-center gap-3"
              >
                <Heart
                  size={20}
                  color={filterOptions.favoritesOnly ? colors.primaryForeground : colors.foreground}
                  fill={filterOptions.favoritesOnly ? colors.primaryForeground : "transparent"}
                />
                <Text
                  style={{
                    color: filterOptions.favoritesOnly
                      ? colors.primaryForeground
                      : colors.foreground,
                  }}
                  className="font-medium"
                >
                  Favorites Only
                </Text>
              </TouchableOpacity>
            </View>

            {/* Actions */}
            <View className="flex-row gap-3">
              <TouchableOpacity
                onPress={() => {
                  setFilterOptions({
                    categories: [],
                    colors: [],
                    season: "",
                    favoritesOnly: false,
                  });
                }}
                style={{ backgroundColor: colors.secondary }}
                className="flex-1 p-4 rounded-xl items-center"
                accessibilityRole="button"
                accessibilityLabel="Clear all filters"
              >
                <Text style={{ color: colors.foreground }} className="font-semibold">
                  Clear All
                </Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => setShowFilterDialog(false)}
                style={{ backgroundColor: colors.primary }}
                className="flex-1 p-4 rounded-xl items-center"
                accessibilityRole="button"
                accessibilityLabel="Apply filters"
              >
                <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                  Apply
                </Text>
              </TouchableOpacity>
            </View>
          </ScrollView>
        </Dialog>

        {/* Add Item Dialog - AI-Powered */}
        <Dialog
          visible={showAddDialog}
          onClose={() => {
            setShowAddDialog(false);
            setSelectedImage(null);
          }}
          title="Add to Closet"
          showCloseButton={true}
        >
          <View className="gap-4">
            {/* Image Selection */}
            <TouchableOpacity
              onPress={showImageOptions}
              accessibilityRole="button"
              accessibilityLabel={selectedImage ? "Change photo" : "Take or choose a photo"}
              accessibilityHint="Opens camera or photo library to add a clothing photo"
              style={{
                backgroundColor: colors.secondary,
                borderWidth: 2,
                borderColor: selectedImage ? colors.primary : colors.border,
                borderStyle: selectedImage ? "solid" : "dashed",
              }}
              className="aspect-[4/5] rounded-2xl items-center justify-center overflow-hidden"
            >
              {selectedImage ? (
                <>
                  <Image
                    source={{ uri: selectedImage }}
                    style={{ width: "100%", height: "100%" }}
                    contentFit="cover"
                  />
                  <View
                    style={{ backgroundColor: "rgba(0,0,0,0.5)" }}
                    className="absolute bottom-0 left-0 right-0 py-2 items-center"
                  >
                    <Text className="text-white text-sm">Tap to change photo</Text>
                  </View>
                </>
              ) : (
                <>
                  <Camera size={48} color={colors.mutedForeground} />
                  <Text style={{ color: colors.mutedForeground }} className="mt-2 font-medium">
                    Take Photo
                  </Text>
                  <Text style={{ color: colors.mutedForeground }} className="text-xs mt-1">
                    or choose from library
                  </Text>
                </>
              )}
            </TouchableOpacity>

            {/* AI Info Banner */}
            <View
              style={{
                backgroundColor: colors.secondary,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="p-3 rounded-xl flex-row gap-3"
            >
              <AlertCircle size={20} color={colors.primary} style={{ marginTop: 2 }} />
              <View className="flex-1">
                <Text style={{ color: colors.foreground }} className="text-sm font-medium mb-1">
                  AI-Powered Detection
                </Text>
                <Text style={{ color: colors.mutedForeground }} className="text-xs leading-5">
                  Our AI will automatically detect clothing items, analyze their colors, categories,
                  and style. You can edit the details after adding.
                </Text>
              </View>
            </View>

            {/* Add Button */}
            <TouchableOpacity
              onPress={handleAddItem}
              disabled={isAddingItem || !selectedImage}
              accessibilityRole="button"
              accessibilityLabel={isAddingItem ? "Analyzing with AI" : "Add to closet"}
              style={{
                backgroundColor: colors.primary,
                opacity: isAddingItem || !selectedImage ? 0.6 : 1,
              }}
              className="p-4 rounded-xl items-center mt-2 flex-row justify-center"
            >
              {isAddingItem && (
                <ActivityIndicator
                  size="small"
                  color={colors.primaryForeground}
                  style={{ marginRight: 8 }}
                />
              )}
              <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                {isAddingItem ? "Analyzing with AI..." : "Add to Closet"}
              </Text>
            </TouchableOpacity>
          </View>
        </Dialog>

        {/* Item Detail Dialog */}
        <Dialog
          visible={showItemDetailDialog}
          onClose={() => {
            setShowItemDetailDialog(false);
            setSelectedItem(null);
            setIsEditingItem(false);
          }}
          title={
            isEditingItem
              ? "Edit Item"
              : (selectedItem as any)?.display_name || selectedItem?.name || "Item Details"
          }
          showCloseButton={true}
        >
          {selectedItem && editedItem ? (
            <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : "height"}>
              <ScrollView
                showsVerticalScrollIndicator={false}
                keyboardShouldPersistTaps="handled"
                contentContainerStyle={{ paddingBottom: 20 }}
              >
                <View className="gap-4">
                  <View
                    style={{
                      backgroundColor: colors.secondary,
                      borderWidth: 1,
                      borderColor: colors.border,
                    }}
                    className="aspect-[4/5] rounded-2xl overflow-hidden"
                  >
                    {selectedItem.imageUrl ? (
                      <Image
                        source={{
                          uri: selectedItem.imageUrl,
                          ...(selectedItem.imageUrl?.includes("s3.")
                            ? {}
                            : { headers: { Authorization: `Bearer ${getAccessToken()}` } }),
                        }}
                        style={{ width: "100%", height: "100%" }}
                        contentFit="cover"
                      />
                    ) : (
                      <View className="flex-1 items-center justify-center">
                        <ImageIcon
                          size={48}
                          color={colors.mutedForeground}
                          style={{ opacity: 0.3 }}
                        />
                      </View>
                    )}
                  </View>

                  {isEditingItem ? (
                    <View className="gap-4">
                      <View>
                        <Text style={{ color: colors.foreground }} className="font-medium mb-2">
                          Item Name
                        </Text>
                        <TextInput
                          value={editedItem.name}
                          onChangeText={(text) =>
                            setEditedItem((prev) => (prev ? { ...prev, name: text } : null))
                          }
                          placeholder="Item name"
                          placeholderTextColor={colors.mutedForeground}
                          style={{
                            backgroundColor: colors.secondary,
                            color: colors.foreground,
                            borderWidth: 1,
                            borderColor: colors.border,
                          }}
                          className="p-4 rounded-xl"
                        />
                      </View>

                      <View>
                        <Text style={{ color: colors.foreground }} className="font-medium mb-2">
                          Category
                        </Text>
                        <View className="flex-row flex-wrap gap-2">
                          {["tops", "dresses", "bottoms", "outerwear", "accessories"].map((cat) => (
                            <TouchableOpacity
                              key={cat}
                              onPress={() =>
                                setEditedItem((prev) => (prev ? { ...prev, category: cat } : null))
                              }
                              style={{
                                backgroundColor:
                                  editedItem.category === cat ? colors.primary : colors.secondary,
                              }}
                              className="px-4 py-2 rounded-full"
                            >
                              <Text
                                style={{
                                  color:
                                    editedItem.category === cat
                                      ? colors.primaryForeground
                                      : colors.foreground,
                                }}
                              >
                                {cat.charAt(0).toUpperCase() + cat.slice(1)}
                              </Text>
                            </TouchableOpacity>
                          ))}
                        </View>
                      </View>

                      <View>
                        <Text style={{ color: colors.foreground }} className="font-medium mb-2">
                          Color
                        </Text>
                        <TextInput
                          value={editedItem.color}
                          onChangeText={(text) =>
                            setEditedItem((prev) => (prev ? { ...prev, color: text } : null))
                          }
                          placeholder="Color"
                          placeholderTextColor={colors.mutedForeground}
                          style={{
                            backgroundColor: colors.secondary,
                            color: colors.foreground,
                            borderWidth: 1,
                            borderColor: colors.border,
                          }}
                          className="p-4 rounded-xl"
                        />
                      </View>
                    </View>
                  ) : (
                    <View className="gap-2">
                      <View className="flex-row items-center justify-between">
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">
                          Category
                        </Text>
                        <Text style={{ color: colors.foreground }} className="font-medium">
                          {selectedItem.category.charAt(0).toUpperCase() +
                            selectedItem.category.slice(1)}
                        </Text>
                      </View>
                      <View className="flex-row items-center justify-between">
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">
                          Color
                        </Text>
                        <Text style={{ color: colors.foreground }} className="font-medium">
                          {selectedItem.color.charAt(0).toUpperCase() + selectedItem.color.slice(1)}
                        </Text>
                      </View>
                      {selectedItem.brand && (
                        <View className="flex-row items-center justify-between">
                          <Text style={{ color: colors.mutedForeground }} className="text-sm">
                            Brand
                          </Text>
                          <Text style={{ color: colors.foreground }} className="font-medium">
                            {selectedItem.brand}
                          </Text>
                        </View>
                      )}
                    </View>
                  )}

                  <View className="flex-row gap-3 mt-2">
                    {isEditingItem ? (
                      <>
                        <TouchableOpacity
                          onPress={() => {
                            setIsEditingItem(false);
                            setEditedItem({
                              name: selectedItem.name,
                              category: selectedItem.category,
                              color: selectedItem.color,
                            });
                          }}
                          accessibilityRole="button"
                          accessibilityLabel="Cancel editing"
                          style={{
                            backgroundColor: colors.secondary,
                          }}
                          className="flex-1 p-4 rounded-xl items-center"
                        >
                          <Text style={{ color: colors.foreground }} className="font-semibold">
                            Cancel
                          </Text>
                        </TouchableOpacity>
                        <TouchableOpacity
                          onPress={handleSaveEdit}
                          disabled={isSavingEdit}
                          accessibilityRole="button"
                          accessibilityLabel={isSavingEdit ? "Saving changes" : "Save changes"}
                          style={{
                            backgroundColor: colors.primary,
                            opacity: isSavingEdit ? 0.6 : 1,
                          }}
                          className="flex-1 p-4 rounded-xl items-center flex-row justify-center"
                        >
                          {isSavingEdit && (
                            <ActivityIndicator
                              size="small"
                              color={colors.primaryForeground}
                              style={{ marginRight: 8 }}
                            />
                          )}
                          <Text
                            style={{ color: colors.primaryForeground }}
                            className="font-semibold"
                          >
                            {isSavingEdit ? "Saving..." : "Save"}
                          </Text>
                        </TouchableOpacity>
                      </>
                    ) : (
                      <>
                        <TouchableOpacity
                          onPress={() => setIsEditingItem(true)}
                          accessibilityRole="button"
                          accessibilityLabel="Edit item"
                          style={{
                            backgroundColor: colors.primary,
                          }}
                          className="flex-1 p-4 rounded-xl items-center"
                        >
                          <Text
                            style={{ color: colors.primaryForeground }}
                            className="font-semibold"
                          >
                            Edit Item
                          </Text>
                        </TouchableOpacity>
                        <TouchableOpacity
                          onPress={handleDeleteItem}
                          disabled={isDeletingItem}
                          accessibilityRole="button"
                          accessibilityLabel={isDeletingItem ? "Deleting item" : "Delete item"}
                          style={{
                            backgroundColor: colors.destructive,
                            opacity: isDeletingItem ? 0.6 : 1,
                          }}
                          className="flex-1 p-4 rounded-xl items-center flex-row justify-center"
                        >
                          {isDeletingItem && (
                            <ActivityIndicator
                              size="small"
                              color="#FFFFFF"
                              style={{ marginRight: 8 }}
                            />
                          )}
                          <Text className="text-white font-semibold">
                            {isDeletingItem ? "Deleting..." : "Delete"}
                          </Text>
                        </TouchableOpacity>
                      </>
                    )}
                  </View>
                </View>
              </ScrollView>
            </KeyboardAvoidingView>
          ) : (
            <View className="items-center justify-center p-8">
              <ActivityIndicator size="large" color={colors.primary} />
              <Text style={{ color: colors.mutedForeground }} className="mt-4">
                Loading item details...
              </Text>
            </View>
          )}
        </Dialog>
      </SafeAreaView>
    </View>
  );
}
