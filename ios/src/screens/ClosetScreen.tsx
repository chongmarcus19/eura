import React, { useState, useEffect, useCallback } from 'react';
import { View, Text, ScrollView, TouchableOpacity, Pressable, TextInput, ActivityIndicator, RefreshControl, Image, Alert } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, Filter, Heart, Plus, ChevronDown, X, Camera, AlertCircle, ImageIcon } from 'lucide-react-native';
import Animated, { FadeIn, FadeInDown, FadeOutUp } from 'react-native-reanimated';
import * as ImagePicker from 'expo-image-picker';
import { Button } from '../components/ui/Button';
import { Dialog } from '../components/ui/Dialog';
import { useSidebar } from '../navigation/RootNavigator';
import { useTheme } from '../theme/ThemeContext';
import { closetService } from '../services/api/closet.service';
import { ClothingItem } from '../services/api/types';

export function ClosetScreen() {
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const { colors, colorScheme } = useTheme();
  const [activeTab, setActiveTab] = useState('all');
  const [sortBy, setSortBy] = useState('recent');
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
    season: '',
    favoritesOnly: false,
  });
  const [newItem, setNewItem] = useState({
    name: '',
    category: 'tops',
    color: '',
  });
  const [selectedImage, setSelectedImage] = useState<string | null>(null);

  // Camera and gallery handlers
  const handleTakePhoto = async () => {
    const { status } = await ImagePicker.requestCameraPermissionsAsync();
    if (status !== 'granted') {
      Alert.alert('Permission Required', 'Camera permission is needed to take photos.');
      return;
    }

    const result = await ImagePicker.launchCameraAsync({
      mediaTypes: ['images'],
      allowsEditing: true,
      aspect: [4, 5],
      quality: 0.8,
    });

    if (!result.canceled && result.assets[0]) {
      setSelectedImage(result.assets[0].uri);
    }
  };

  const handlePickImage = async () => {
    const { status } = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (status !== 'granted') {
      Alert.alert('Permission Required', 'Photo library permission is needed to select images.');
      return;
    }

    const result = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ['images'],
      allowsEditing: true,
      aspect: [4, 5],
      quality: 0.8,
    });

    if (!result.canceled && result.assets[0]) {
      setSelectedImage(result.assets[0].uri);
    }
  };

  const showImageOptions = () => {
    Alert.alert(
      'Add Photo',
      'Choose how to add a photo of your item',
      [
        { text: 'Take Photo', onPress: handleTakePhoto },
        { text: 'Choose from Library', onPress: handlePickImage },
        { text: 'Cancel', style: 'cancel' },
      ]
    );
  };

  // Fetch items from API
  const fetchItems = useCallback(async (showRefresh = false) => {
    if (showRefresh) {
      setIsRefreshing(true);
    } else {
      setIsLoading(true);
    }
    setError(null);

    try {
      const response = await closetService.getItems({
        category: activeTab !== 'all' ? activeTab : undefined,
      });
      setItems(response.items);
    } catch (err: any) {
      console.error('Error fetching closet items:', err);
      setError(err.message || 'Failed to load closet items');
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, [activeTab]);

  useEffect(() => {
    setActiveScreen('Closet');
    fetchItems();
  }, []);

  // Refetch when tab changes
  useEffect(() => {
    fetchItems();
  }, [activeTab]);

  const tabs = [
    { value: 'all', label: 'All' },
    { value: 'tops', label: 'Tops' },
    { value: 'dresses', label: 'Dresses' },
    { value: 'bottoms', label: 'Bottoms' },
    { value: 'outerwear', label: 'Outerwear' },
    { value: 'accessories', label: 'Accessories' },
  ];

  const sortOptions = [
    { value: 'recent', label: 'Recently Worn' },
    { value: 'recommended', label: 'Recommended' },
    { value: 'seasonal', label: 'Seasonal' },
    { value: 'color', label: 'By Color' },
  ];

  const applyFilters = (clothingItems: ClothingItem[]) => {
    let filtered = clothingItems;

    // Filter by selected categories (in addition to tab)
    if (filterOptions.categories.length > 0) {
      filtered = filtered.filter((item) => filterOptions.categories.includes(item.category));
    }

    // Filter by selected colors
    if (filterOptions.colors.length > 0) {
      filtered = filtered.filter((item) => filterOptions.colors.includes(item.color));
    }

    // Filter by favorites
    if (filterOptions.favoritesOnly) {
      filtered = filtered.filter((item) => item.isFavorite);
    }

    // Sort items
    switch (sortBy) {
      case 'recent':
        filtered = filtered.sort((a, b) => 
          new Date(b.lastWorn || 0).getTime() - new Date(a.lastWorn || 0).getTime()
        );
        break;
      case 'color':
        filtered = filtered.sort((a, b) => a.color.localeCompare(b.color));
        break;
      default:
        break;
    }

    return filtered;
  };

  const filteredItems = applyFilters(items);

  const toggleFavorite = async (itemId: string) => {
    try {
      const updatedItem = await closetService.toggleFavorite(itemId);
      setItems(prevItems => 
        prevItems.map(item => item.id === itemId ? updatedItem : item)
      );
    } catch (err: any) {
      console.error('Error toggling favorite:', err);
      // Optionally show an error toast
    }
  };

  const handleAddItem = async () => {
    if (!newItem.name || !newItem.color) return;
    
    setIsAddingItem(true);
    try {
      // Convert image to base64 if selected
      let imageBase64 = undefined;
      if (selectedImage) {
        const response = await fetch(selectedImage);
        const blob = await response.blob();
        const reader = new FileReader();
        
        imageBase64 = await new Promise<string>((resolve, reject) => {
          reader.onloadend = () => {
            const base64data = reader.result as string;
            // Remove data URL prefix if present
            const base64 = base64data.split(',')[1] || base64data;
            resolve(base64);
          };
          reader.onerror = reject;
          reader.readAsDataURL(blob);
        });
      }

      const createdItem = await closetService.createItem({
        name: newItem.name,
        category: newItem.category,
        color: newItem.color,
        brand: '',
        season: [],
        tags: [],
        image: imageBase64,
      });
      
      setItems(prevItems => [createdItem, ...prevItems]);
      setShowAddDialog(false);
      setNewItem({ name: '', category: 'tops', color: '' });
      setSelectedImage(null);
    } catch (err: any) {
      console.error('Error adding item:', err);
      Alert.alert('Error', 'Failed to add item. Please try again.');
    } finally {
      setIsAddingItem(false);
    }
  };

  const toggleFilterOption = (type: 'categories' | 'colors', value: string) => {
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
        <View style={{ borderBottomWidth: 1, borderBottomColor: colors.border }} className="px-4 py-3">
          <View className="flex-row items-center justify-between mb-4">
            <TouchableOpacity 
              onPress={() => setSidebarVisible(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
            >
              <Menu color={colors.foreground} size={24} />
            </TouchableOpacity>
            <Text style={{ color: colors.foreground }} className="text-xl font-semibold">Closet</Text>
            <TouchableOpacity
              onPress={() => setShowFilterDialog(true)}
              className="w-10 h-10 items-center justify-center rounded-full"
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
                  onPress={() => setActiveTab(tab.value)}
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
              style={{
                backgroundColor: colors.card,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="p-4 rounded-xl flex-row items-center justify-between"
            >
              <Text style={{ color: colors.foreground }}>
                {sortOptions.find((opt) => opt.value === sortBy)?.label || 'Sort by'}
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
                    style={{
                      backgroundColor: sortBy === option.value ? colors.secondary : 'transparent',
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
          {isLoading && (
            <View className="flex-1 items-center justify-center py-20">
              <ActivityIndicator size="large" color={colors.primary} />
              <Text style={{ color: colors.mutedForeground }} className="mt-4">
                Loading your closet...
              </Text>
            </View>
          )}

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
                  entering={FadeIn.delay(index * 50)}
                  className="w-[48%] mb-4"
                >
                  <View
                    style={{ backgroundColor: colors.secondary }}
                    className="aspect-[4/5] rounded-2xl items-center justify-center overflow-hidden"
                  >
                    {item.imageUrl ? (
                      <Image
                        source={{ uri: item.imageUrl }}
                        style={{ width: '100%', height: '100%' }}
                        resizeMode="cover"
                      />
                    ) : (
                      <>
                        <ImageIcon size={48} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                        <Text style={{ color: colors.mutedForeground }} className="text-center px-2 opacity-40 mt-2">
                          {item.name}
                        </Text>
                      </>
                    )}
                  </View>
                  <Pressable
                    onPress={() => toggleFavorite(item.id)}
                    style={{ backgroundColor: colors.card }}
                    className="absolute top-3 right-3 p-2 rounded-full shadow-sm"
                  >
                    <Heart
                      size={16}
                      color={item.isFavorite ? colors.primary : colors.foreground}
                      fill={item.isFavorite ? colors.primary : 'transparent'}
                    />
                  </Pressable>
                  <View className="mt-2">
                    <Text style={{ color: colors.foreground }} className="font-medium">{item.name}</Text>
                    <Text style={{ color: colors.mutedForeground }} className="text-sm">{item.color}</Text>
                  </View>
                </Animated.View>
              ))}
            </View>
          )}
        </ScrollView>

        {/* Floating Add Button */}
        <Animated.View
          entering={FadeIn.delay(300)}
          className="absolute bottom-6 right-6"
        >
          <TouchableOpacity
            onPress={() => setShowAddDialog(true)}
            style={{ backgroundColor: colors.primary }}
            className="w-14 h-14 rounded-full items-center justify-center shadow-lg"
          >
            <Plus size={24} color={colors.primaryForeground} />
          </TouchableOpacity>
        </Animated.View>

        {/* Filter Dialog */}
        <Dialog visible={showFilterDialog} onClose={() => setShowFilterDialog(false)} title="Filter Items">
          <ScrollView className="max-h-96" showsVerticalScrollIndicator={false}>
            {/* Categories */}
            <View className="mb-6">
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">Categories</Text>
              <View className="flex-row flex-wrap gap-2">
                {['tops', 'dresses', 'bottoms', 'outerwear', 'accessories'].map((cat) => (
                  <TouchableOpacity
                    key={cat}
                    onPress={() => toggleFilterOption('categories', cat)}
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
              <Text style={{ color: colors.foreground }} className="font-semibold mb-3">Colors</Text>
              <View className="flex-row flex-wrap gap-2">
                {['Black', 'White', 'Blue', 'Pink', 'Brown', 'Beige', 'Gray'].map((col) => (
                  <TouchableOpacity
                    key={col}
                    onPress={() => toggleFilterOption('colors', col)}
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
                style={{
                  backgroundColor: filterOptions.favoritesOnly ? colors.primary : colors.secondary,
                }}
                className="p-4 rounded-xl flex-row items-center gap-3"
              >
                <Heart
                  size={20}
                  color={filterOptions.favoritesOnly ? colors.primaryForeground : colors.foreground}
                  fill={filterOptions.favoritesOnly ? colors.primaryForeground : 'transparent'}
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
                  setFilterOptions({ categories: [], colors: [], season: '', favoritesOnly: false });
                }}
                style={{ backgroundColor: colors.secondary }}
                className="flex-1 p-4 rounded-xl items-center"
              >
                <Text style={{ color: colors.foreground }} className="font-semibold">Clear All</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => setShowFilterDialog(false)}
                style={{ backgroundColor: colors.primary }}
                className="flex-1 p-4 rounded-xl items-center"
              >
                <Text style={{ color: colors.primaryForeground }} className="font-semibold">Apply</Text>
              </TouchableOpacity>
            </View>
          </ScrollView>
        </Dialog>

        {/* Add Item Dialog */}
        <Dialog visible={showAddDialog} onClose={() => { setShowAddDialog(false); setSelectedImage(null); }} title="Add New Item">
          <View className="gap-4">
            <TouchableOpacity
              onPress={showImageOptions}
              style={{
                backgroundColor: colors.secondary,
                borderWidth: 2,
                borderColor: selectedImage ? colors.primary : colors.border,
                borderStyle: selectedImage ? 'solid' : 'dashed',
              }}
              className="aspect-[4/5] rounded-2xl items-center justify-center overflow-hidden"
            >
              {selectedImage ? (
                <>
                  <Image
                    source={{ uri: selectedImage }}
                    style={{ width: '100%', height: '100%' }}
                    resizeMode="cover"
                  />
                  <View 
                    style={{ backgroundColor: 'rgba(0,0,0,0.5)' }}
                    className="absolute bottom-0 left-0 right-0 py-2 items-center"
                  >
                    <Text className="text-white text-sm">Tap to change photo</Text>
                  </View>
                </>
              ) : (
                <>
                  <Camera size={48} color={colors.mutedForeground} />
                  <Text style={{ color: colors.mutedForeground }} className="mt-2">Take Photo</Text>
                  <Text style={{ color: colors.mutedForeground }} className="text-xs mt-1">or choose from library</Text>
                </>
              )}
            </TouchableOpacity>

            <View>
              <Text style={{ color: colors.foreground }} className="font-medium mb-2">Item Name</Text>
              <TextInput
                value={newItem.name}
                onChangeText={(text) => setNewItem((prev) => ({ ...prev, name: text }))}
                placeholder="e.g., Black Blazer"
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
              <Text style={{ color: colors.foreground }} className="font-medium mb-2">Category</Text>
              <View className="flex-row flex-wrap gap-2">
                {['tops', 'dresses', 'bottoms', 'outerwear', 'accessories'].map((cat) => (
                  <TouchableOpacity
                    key={cat}
                    onPress={() => setNewItem((prev) => ({ ...prev, category: cat }))}
                    style={{
                      backgroundColor:
                        newItem.category === cat ? colors.primary : colors.secondary,
                    }}
                    className="px-4 py-2 rounded-full"
                  >
                    <Text
                      style={{
                        color:
                          newItem.category === cat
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
              <Text style={{ color: colors.foreground }} className="font-medium mb-2">Color</Text>
              <TextInput
                value={newItem.color}
                onChangeText={(text) => setNewItem((prev) => ({ ...prev, color: text }))}
                placeholder="e.g., Black"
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

            <TouchableOpacity
              onPress={handleAddItem}
              disabled={isAddingItem || !newItem.name || !newItem.color}
              style={{ 
                backgroundColor: colors.primary,
                opacity: isAddingItem || !newItem.name || !newItem.color ? 0.6 : 1,
              }}
              className="p-4 rounded-xl items-center mt-2 flex-row justify-center"
            >
              {isAddingItem && (
                <ActivityIndicator size="small" color={colors.primaryForeground} style={{ marginRight: 8 }} />
              )}
              <Text style={{ color: colors.primaryForeground }} className="font-semibold">
                {isAddingItem ? 'Adding...' : 'Add to Closet'}
              </Text>
            </TouchableOpacity>
          </View>
        </Dialog>
      </SafeAreaView>
    </View>
  );
}
