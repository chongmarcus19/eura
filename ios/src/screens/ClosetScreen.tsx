import React, { useState, useEffect } from 'react';
import { View, Text, ScrollView, TouchableOpacity, Pressable, TextInput } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, Filter, Heart, Plus, ChevronDown, X, Camera } from 'lucide-react-native';
import Animated, { FadeIn, FadeInDown, FadeOutUp } from 'react-native-reanimated';
import { Button } from '../components/ui/Button';
import { Dialog } from '../components/ui/Dialog';
import { useSidebar } from '../navigation/RootNavigator';
import { useTheme } from '../theme/ThemeContext';

export function ClosetScreen() {
  const { setSidebarVisible, setActiveScreen } = useSidebar();
  const { colors, colorScheme } = useTheme();
  const [activeTab, setActiveTab] = useState('all');
  const [sortBy, setSortBy] = useState('recent');
  const [favorites, setFavorites] = useState<number[]>([]);
  const [showFilterDialog, setShowFilterDialog] = useState(false);
  const [showSortDropdown, setShowSortDropdown] = useState(false);
  const [showAddDialog, setShowAddDialog] = useState(false);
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

  useEffect(() => {
    setActiveScreen('Closet');
  }, []);

  // Mock closet items
  const mockItems = [
    { id: 1, name: 'Black Blazer', category: 'outerwear', color: 'Black' },
    { id: 2, name: 'White Tee', category: 'tops', color: 'White' },
    { id: 3, name: 'Blue Jeans', category: 'bottoms', color: 'Blue' },
    { id: 4, name: 'Floral Dress', category: 'dresses', color: 'Pink' },
    { id: 5, name: 'Leather Jacket', category: 'outerwear', color: 'Brown' },
    { id: 6, name: 'Silk Blouse', category: 'tops', color: 'Beige' },
    { id: 7, name: 'Wide Pants', category: 'bottoms', color: 'Gray' },
    { id: 8, name: 'Sneakers', category: 'accessories', color: 'White' },
  ];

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

  const applyFilters = (items: typeof mockItems) => {
    let filtered = items;

    // Filter by active tab
    if (activeTab !== 'all') {
      filtered = filtered.filter((item) => item.category === activeTab);
    }

    // Filter by selected categories
    if (filterOptions.categories.length > 0) {
      filtered = filtered.filter((item) => filterOptions.categories.includes(item.category));
    }

    // Filter by selected colors
    if (filterOptions.colors.length > 0) {
      filtered = filtered.filter((item) => filterOptions.colors.includes(item.color));
    }

    // Filter by favorites
    if (filterOptions.favoritesOnly) {
      filtered = filtered.filter((item) => favorites.includes(item.id));
    }

    return filtered;
  };

  const filteredItems = applyFilters(mockItems);

  const toggleFavorite = (itemId: number) => {
    if (favorites.includes(itemId)) {
      setFavorites(favorites.filter((id) => id !== itemId));
    } else {
      setFavorites([...favorites, itemId]);
    }
  };

  const handleAddItem = () => {
    if (newItem.name && newItem.color) {
      // In a real app, this would add to your data store
      console.log('Adding item:', newItem);
      setShowAddDialog(false);
      setNewItem({ name: '', category: 'tops', color: '' });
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
        <Pressable
          onPress={() => setShowSortDropdown(false)}
          className="flex-1"
        >
          <ScrollView className="flex-1 px-4 pt-4" showsVerticalScrollIndicator={false}>
            <View className="flex-row flex-wrap justify-between pb-20">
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
                    <Text style={{ color: colors.mutedForeground }} className="text-center px-2 opacity-40">
                      {item.name}
                    </Text>
                  </View>
                  <Pressable
                    onPress={() => toggleFavorite(item.id)}
                    style={{ backgroundColor: colors.card }}
                    className="absolute top-3 right-3 p-2 rounded-full shadow-sm"
                  >
                    <Heart
                      size={16}
                      color={favorites.includes(item.id) ? colors.primary : colors.foreground}
                      fill={favorites.includes(item.id) ? colors.primary : 'transparent'}
                    />
                  </Pressable>
                  <View className="mt-2">
                    <Text style={{ color: colors.foreground }} className="font-medium">{item.name}</Text>
                    <Text style={{ color: colors.mutedForeground }} className="text-sm">{item.color}</Text>
                  </View>
                </Animated.View>
              ))}
            </View>
          </ScrollView>
        </Pressable>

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
        <Dialog visible={showAddDialog} onClose={() => setShowAddDialog(false)} title="Add New Item">
          <View className="gap-4">
            <TouchableOpacity
              style={{
                backgroundColor: colors.secondary,
                borderWidth: 2,
                borderColor: colors.border,
                borderStyle: 'dashed',
              }}
              className="aspect-[4/5] rounded-2xl items-center justify-center"
            >
              <Camera size={48} color={colors.mutedForeground} />
              <Text style={{ color: colors.mutedForeground }} className="mt-2">Add Photo</Text>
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
              style={{ backgroundColor: colors.primary }}
              className="p-4 rounded-xl items-center mt-2"
            >
              <Text style={{ color: colors.primaryForeground }} className="font-semibold">Add to Closet</Text>
            </TouchableOpacity>
          </View>
        </Dialog>
      </SafeAreaView>
    </View>
  );
}
