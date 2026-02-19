import React, { useState, useEffect, useCallback, useRef } from 'react';
import { View, Text, ScrollView, TouchableOpacity, Pressable, TextInput, Alert, ActivityIndicator, RefreshControl, Image } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Menu, Shuffle, Scan, Sparkles, Save, Share, X, Calendar, Plus, AlertCircle, ImageIcon, Trash2 } from 'lucide-react-native';
import Animated, { FadeIn, FadeInDown } from 'react-native-reanimated';
import { Button } from '../components/ui/Button';
import { Dialog } from '../components/ui/Dialog';
import { useSidebar } from '../navigation/RootNavigator';
import { useTheme } from '../theme/ThemeContext';
import { closetService } from '../services/api/closet.service';
import { outfitService, deleteOutfit } from '../services/api/outfit.service';
import { ClothingItem, Outfit, CreateOutfitRequest, LayerPosition, LAYER_DISPLAY_ORDER, LAYER_POSITION_LABELS } from '../services/api/types';
import { getAccessToken } from '../services/api';
import { trackOutfitSaved } from '../services/api/tracking.service';

// Legacy interface for current outfit building
interface OutfitBuildItem {
  id: string;
  name: string;
  category: string;
  /** Layer position derived from backend (under/base/mid/outer/bottom/full/feet/accent) */
  layerPosition?: LayerPosition;
}

/**
 * Sort outfit items in layer-display order (innermost → outermost) so the
 * list always reads as a visual stack rather than insertion order.
 */
function sortByLayerOrder(items: OutfitBuildItem[]): OutfitBuildItem[] {
  return [...items].sort((a, b) => {
    const ai = LAYER_DISPLAY_ORDER.indexOf(a.layerPosition as LayerPosition);
    const bi = LAYER_DISPLAY_ORDER.indexOf(b.layerPosition as LayerPosition);
    const aOrder = ai === -1 ? LAYER_DISPLAY_ORDER.length : ai;
    const bOrder = bi === -1 ? LAYER_DISPLAY_ORDER.length : bi;
    return aOrder - bOrder;
  });
}

/**
 * Return user-friendly layer label for an item.
 * Falls back to category string if layer_position not set.
 */
function getLayerLabel(item: OutfitBuildItem): string {
  if (item.layerPosition && LAYER_POSITION_LABELS[item.layerPosition]) {
    return LAYER_POSITION_LABELS[item.layerPosition];
  }
  return item.category;
}

/**
 * Derive simple gap hints from the current outfit's layer positions.
 * Returns up to 2 structured hint objects for missing essential slots.
 */
function deriveGapHints(items: OutfitBuildItem[]): { message: string; label: string; examples: string }[] {
  if (items.length === 0) return [];
  const layers = new Set(items.map(i => i.layerPosition).filter(Boolean));
  const hints: { message: string; label: string; examples: string }[] = [];
  if (!layers.has('bottom') && !layers.has('full')) {
    hints.push({ label: 'Bottoms', examples: 'pants, skirt, shorts', message: 'Missing bottoms — add pants, a skirt, or shorts.' });
  }
  if (!layers.has('feet')) {
    hints.push({ label: 'Shoes', examples: 'sneakers, boots, loafers', message: "No shoes yet — don't forget footwear!" });
  }
  if (items.length >= 2 && !layers.has('outer') && !layers.has('mid') && !layers.has('full')) {
    hints.push({ label: 'Mid / Outer Layer', examples: 'sweater, cardigan, jacket, coat', message: 'Try adding a mid or outer layer to complete the look.' });
  }
  return hints.slice(0, 2);
}

export function OutfitLabScreen() {
  const { setSidebarVisible, setActiveScreen, setMartGap, navigation } = useSidebar();
  const { colors } = useTheme();
  const [activeTab, setActiveTab] = useState('build');
  const [isBuilding, setIsBuilding] = useState(false);
  const [currentOutfit, setCurrentOutfit] = useState<OutfitBuildItem[]>([]);
  const [outfitName, setOutfitName] = useState('');
  const [showSaveDialog, setShowSaveDialog] = useState(false);
  const [selectedDate, setSelectedDate] = useState<Date | null>(null);
  const [showScheduleDialog, setShowScheduleDialog] = useState(false);
  const [selectedOutfit, setSelectedOutfit] = useState<Outfit | null>(null);
  const [showOutfitDetailDialog, setShowOutfitDetailDialog] = useState(false);
  const [scheduledOutfits, setScheduledOutfits] = useState<{ [key: string]: Outfit }>({});
  const [showSaveWithDateDialog, setShowSaveWithDateDialog] = useState(false);
  const [showScheduleWithCalendarDialog, setShowScheduleWithCalendarDialog] = useState(false);
  const [showVisualizationDialog, setShowVisualizationDialog] = useState(false);
  const [visualizationImage, setVisualizationImage] = useState<string | null>(null);
  const [isVisualizing, setIsVisualizing] = useState(false);
  const [visualizationProgress, setVisualizationProgress] = useState<string>('');

  // API state
  const [savedOutfits, setSavedOutfits] = useState<Outfit[]>([]);
  const [availableItems, setAvailableItems] = useState<ClothingItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Track how the current outfit was generated for analytics
  const generationTriggerRef = useRef<'random' | 'manual' | 'ai'>('manual');

  // Fetch data from API
  const fetchData = useCallback(async (showRefresh = false) => {
    if (showRefresh) {
      setIsRefreshing(true);
    } else {
      setIsLoading(true);
    }
    setError(null);

    try {
      const [outfitsResponse, itemsResponse] = await Promise.all([
        outfitService.getOutfits(),
        closetService.getItems(),
      ]);

      setSavedOutfits(outfitsResponse.outfits);
      setAvailableItems(itemsResponse.items);
    } catch (err: any) {
      console.error('Error fetching outfit lab data:', err);
      setError(err.message || 'Failed to load data');
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, []);

  useEffect(() => {
    setActiveScreen('OutfitLab');
    fetchData();
  }, []);

  const handleRandomOutfit = async () => {
    if (availableItems.length === 0) {
      Alert.alert('No Items', 'Add items to your closet first to generate outfits.');
      return;
    }
    // Generate a random outfit with 3-5 items from available items
    const numItems = Math.floor(Math.random() * 3) + 3;
    const shuffled = [...availableItems].sort(() => 0.5 - Math.random());
    const randomOutfit = shuffled.slice(0, Math.min(numItems, shuffled.length)).map(item => ({
      id: item.id,
      name: item.name,
      category: item.category,
      layerPosition: (item as any).layerPosition as LayerPosition | undefined,
    }));
    generationTriggerRef.current = 'random';
    setCurrentOutfit(randomOutfit);
    setIsBuilding(true);
  };

  const handleVisualizeOutfit = async () => {
    // Validation: Check if outfit exists
    if (currentOutfit.length === 0) {
      Alert.alert('No Outfit', 'Please add items to your outfit first.');
      return;
    }
    
    // Validation: Check item count
    if (currentOutfit.length > 10) {
      Alert.alert(
        'Too Many Items', 
        'Visualization works best with up to 10 items. Please remove some items and try again.'
      );
      return;
    }
    
    // Validation: Check if items have images
    const outfitItems = currentOutfit
      .map(outfitItem => availableItems.find(item => item.id === outfitItem.id))
      .filter(item => item !== undefined) as ClothingItem[];
    
    if (outfitItems.length === 0) {
      Alert.alert('Error', 'Could not find item details');
      return;
    }
    
    const itemsWithoutImages = outfitItems.filter(item => !item.imageUrl);
    if (itemsWithoutImages.length > 0) {
      Alert.alert(
        'Missing Images', 
        `${itemsWithoutImages.length} item(s) don't have images. Please remove them or add images first.`
      );
      return;
    }
    
    setIsVisualizing(true);
    setVisualizationProgress('Preparing outfit...');
    
    try {
      // Extract item IDs
      const itemIds = currentOutfit.map(item => item.id);
      
      // Update progress
      setTimeout(() => {
        if (isVisualizing) setVisualizationProgress('Generating visualization...');
      }, 2000);
      
      setTimeout(() => {
        if (isVisualizing) setVisualizationProgress('Almost done...');
      }, 10000);
      
      // Call visualization API with timeout
      const timeoutPromise = new Promise<never>((_, reject) => {
        setTimeout(() => reject(new Error('Visualization is taking longer than expected. Please try again.')), 60000);
      });
      
      const visualizationPromise = outfitService.visualizeOutfit({
        itemIds,
        mannequinGender: 'male',
      });
      
      const result = await Promise.race([visualizationPromise, timeoutPromise]);
      
      if (result.success && result.image) {
        setVisualizationImage(`data:image/png;base64,${result.image}`);
        setShowVisualizationDialog(true);
      } else {
        Alert.alert('Error', result.error || 'Failed to generate visualization');
      }
    } catch (err: any) {
      console.error('Error visualizing outfit:', err);
      Alert.alert('Error', err.message || 'Failed to visualize outfit. Please check your internet connection and try again.');
    } finally {
      setIsVisualizing(false);
      setVisualizationProgress('');
    }
  };

  const handleBuildOutfit = () => {
    generationTriggerRef.current = 'manual';
    setIsBuilding(true);
    setCurrentOutfit([]);
  };

  const handleAskMira = () => {
    Alert.alert(
      'Ask Eura',
      'What would you like help with?\n\n• Suggest an outfit\n• Match colors\n• Style advice\n• Occasion-based recommendations',
      [
        { text: 'Suggest Outfit', onPress: handleRandomOutfit },
        { text: 'Style Advice', onPress: () => {} },
        { text: 'Cancel', style: 'cancel' },
      ]
    );
  };

  const addItemToOutfit = (item: ClothingItem) => {
    if (!currentOutfit.find((i) => i.id === item.id)) {
      setCurrentOutfit([...currentOutfit, {
        id: item.id,
        name: item.name,
        category: item.category,
        layerPosition: (item as any).layerPosition as LayerPosition | undefined,
      }]);
    }
  };

  const removeItemFromOutfit = (itemId: string) => {
    setCurrentOutfit(currentOutfit.filter((item) => item.id !== itemId));
  };

  const handleSaveOutfit = () => {
    if (currentOutfit.length === 0) {
      Alert.alert('Empty Outfit', 'Please add items to your outfit before saving.');
      return;
    }
    setShowSaveDialog(true);
  };

  const confirmSaveOutfit = async () => {
    if (!outfitName.trim()) {
      Alert.alert('Name Required', 'Please enter a name for your outfit.');
      return;
    }
    
    setIsSaving(true);
    try {
      const newOutfit = await outfitService.createOutfit({
        name: outfitName,
        itemIds: currentOutfit.map(item => item.id),
        occasion: '',
        season: '',
        tags: [],
      });

      // Fire-and-forget: log generation + saved action for ML training data
      trackOutfitSaved(
        currentOutfit.map(item => item.id),
        newOutfit.id,
        generationTriggerRef.current,
      );

      setSavedOutfits(prev => [...prev, newOutfit]);
      setShowSaveDialog(false);
      setOutfitName('');
      setIsBuilding(false);
      setCurrentOutfit([]);
      setActiveTab('saved');
      Alert.alert('Success', `"${outfitName}" has been saved to your outfits!`);
    } catch (err: any) {
      console.error('Error saving outfit:', err);
      Alert.alert('Error', err.message || 'Failed to save outfit');
    } finally {
      setIsSaving(false);
    }
  };

  const handleScheduleOutfit = async (outfit: Outfit, date: Date) => {
    try {
      await outfitService.scheduleOutfit(outfit.id, date.toISOString());
      const dateKey = date.toISOString().split('T')[0];
      setScheduledOutfits((prev) => ({ ...prev, [dateKey]: outfit }));
      Alert.alert('Outfit Scheduled', `"${outfit.name}" has been scheduled for ${date.toLocaleDateString()}.`);
      setShowScheduleDialog(false);
      setSelectedDate(null);
    } catch (err: any) {
      console.error('Error scheduling outfit:', err);
      Alert.alert('Error', err.message || 'Failed to schedule outfit');
    }
  };

  const handleViewOutfitDetails = (outfit: Outfit) => {
    setSelectedOutfit(outfit);
    setShowOutfitDetailDialog(true);
  };

  const handleDeleteOutfit = (outfitId: string, outfitName: string) => {
    Alert.alert(
      'Delete Outfit',
      `Are you sure you want to delete "${outfitName}"? This cannot be undone.`,
      [
        {
          text: 'Cancel',
          style: 'cancel',
        },
        {
          text: 'Delete',
          style: 'destructive',
          onPress: async () => {
            try {
              await deleteOutfit(outfitId);
              // Remove from local state
              setSavedOutfits(prev => prev.filter(o => o.id !== outfitId));
              Alert.alert('Success', 'Outfit deleted successfully');
            } catch (error) {
              console.error('Error deleting outfit:', error);
              Alert.alert('Error', 'Failed to delete outfit. Please try again.');
            }
          },
        },
      ]
    );
  };

  const handleSaveWithDate = () => {
    if (currentOutfit.length === 0) {
      Alert.alert('Empty Outfit', 'Please add items to your outfit before saving.');
      return;
    }
    setShowSaveWithDateDialog(true);
  };

  const handleScheduleWithCalendar = (date: Date) => {
    if (!selectedOutfit) {
      Alert.alert('No Outfit Selected', 'Please select an outfit to schedule.');
      return;
    }
    const dateKey = date.toISOString().split('T')[0];
    setScheduledOutfits((prev) => ({ ...prev, [dateKey]: selectedOutfit }));
    Alert.alert('Outfit Scheduled', `"${selectedOutfit.name}" has been scheduled for ${date.toLocaleDateString()}.`);
    setShowScheduleWithCalendarDialog(false);
    setSelectedDate(null);
  };

  const confirmSaveWithDate = async (date: Date) => {
    if (!outfitName.trim()) {
      Alert.alert('Name Required', 'Please enter a name for your outfit.');
      return;
    }
    
    setIsSaving(true);
    try {
      const newOutfit = await outfitService.createOutfit({
        name: outfitName,
        itemIds: currentOutfit.map(item => item.id),
        occasion: '',
        season: '',
        tags: [],
      });
      
      // Schedule the outfit
      await outfitService.scheduleOutfit(newOutfit.id, date.toISOString());
      
      setSavedOutfits(prev => [...prev, newOutfit]);
      const dateKey = date.toISOString().split('T')[0];
      setScheduledOutfits((prev) => ({ ...prev, [dateKey]: newOutfit }));
      setShowSaveWithDateDialog(false);
      setShowSaveDialog(false);
      setOutfitName('');
      setIsBuilding(false);
      setCurrentOutfit([]);
      setActiveTab('calendar');
      Alert.alert('Success', `"${outfitName}" has been saved and scheduled for ${date.toLocaleDateString()}!`);
    } catch (err: any) {
      console.error('Error saving outfit:', err);
      Alert.alert('Error', err.message || 'Failed to save outfit');
    } finally {
      setIsSaving(false);
    }
  };

  const getScheduledOutfitForDate = (date: Date) => {
    const dateKey = date.toISOString().split('T')[0];
    return scheduledOutfits[dateKey];
  };

  const removeScheduledOutfit = (date: Date) => {
    const dateKey = date.toISOString().split('T')[0];
    setScheduledOutfits((prev) => {
      const updated = { ...prev };
      delete updated[dateKey];
      return updated;
    });
  };

  const tabs = [
    { value: 'build', label: 'Build' },
    { value: 'calendar', label: 'Calendar' },
    { value: 'saved', label: 'Saved' },
  ];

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
            <Text style={{ color: colors.foreground }} className="text-xl font-semibold">Outfit Lab</Text>
            {isBuilding && (
              <TouchableOpacity
                onPress={() => {
                  setIsBuilding(false);
                  setCurrentOutfit([]);
                }}
              >
                <X color={colors.foreground} size={24} />
              </TouchableOpacity>
            )}
            {!isBuilding && <View className="w-10" />}
          </View>

          {/* Tabs */}
          <View style={{ backgroundColor: colors.secondary }} className="flex-row rounded-2xl p-1">
            {tabs.map((tab) => (
              <TouchableOpacity
                key={tab.value}
                onPress={() => setActiveTab(tab.value)}
                style={{
                  backgroundColor: activeTab === tab.value ? colors.card : 'transparent',
                }}
                className="flex-1 py-2.5 rounded-xl"
              >
                <Text
                  style={{
                    color: activeTab === tab.value ? colors.foreground : colors.mutedForeground,
                  }}
                  className="text-center font-medium"
                >
                  {tab.label}
                </Text>
              </TouchableOpacity>
            ))}
          </View>
        </View>

        <ScrollView 
          className="flex-1 px-4 pt-4" 
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={isRefreshing}
              onRefresh={() => fetchData(true)}
              tintColor={colors.primary}
            />
          }
        >
          {/* Loading State */}
          {isLoading && (
            <View className="flex-1 items-center justify-center py-20">
              <ActivityIndicator size="large" color={colors.primary} />
              <Text style={{ color: colors.mutedForeground }} className="mt-4">
                Loading...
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
                onPress={() => fetchData()}
                style={{ backgroundColor: colors.primary }}
                className="mt-4 px-6 py-3 rounded-full"
              >
                <Text style={{ color: colors.primaryForeground }} className="font-medium">
                  Retry
                </Text>
              </TouchableOpacity>
            </View>
          )}

          {!isLoading && !error && activeTab === 'build' && (
            <View className="gap-6 pb-8">
              {!isBuilding ? (
                <>
                  {/* AI Tools */}
                  <View className="flex-row gap-3">
                    <TouchableOpacity
                      onPress={handleRandomOutfit}
                      style={{
                        backgroundColor: colors.secondary,
                        borderWidth: 2,
                        borderColor: colors.border,
                      }}
                      className="flex-1 p-4 rounded-2xl"
                    >
                      <Shuffle size={24} color={colors.foreground} style={{ alignSelf: 'center', marginBottom: 8 }} />
                      <Text style={{ color: colors.foreground }} className="text-center font-medium">Random</Text>
                    </TouchableOpacity>
                    <TouchableOpacity
                      onPress={handleVisualizeOutfit}
                      style={{
                        backgroundColor: colors.secondary,
                        borderWidth: 2,
                        borderColor: colors.border,
                      }}
                      className="flex-1 p-4 rounded-2xl"
                    >
                      <Scan size={24} color={colors.foreground} style={{ alignSelf: 'center', marginBottom: 8 }} />
                      <Text style={{ color: colors.foreground }} className="text-center font-medium">Visualize</Text>
                    </TouchableOpacity>
                  </View>

                  {/* Build Area */}
                  <View className="gap-4">
                    <View className="flex-row items-center justify-between">
                      <Text style={{ color: colors.foreground }} className="text-lg font-semibold">Your Outfit</Text>
                      <TouchableOpacity onPress={handleAskMira}>
                        <Text style={{ color: colors.primary }} className="font-medium">Ask Eura</Text>
                      </TouchableOpacity>
                    </View>

                    <View
                      style={{
                        borderWidth: 2,
                        borderColor: colors.border,
                        borderStyle: 'dashed',
                      }}
                      className="rounded-2xl p-8 items-center"
                    >
                      <Text style={{ color: colors.mutedForeground }} className="mb-4">Start building your outfit</Text>
                      <TouchableOpacity
                        onPress={handleBuildOutfit}
                        style={{ backgroundColor: colors.primary }}
                        className="rounded-full px-6 py-3"
                      >
                        <Text style={{ color: colors.primaryForeground }} className="font-semibold">Build Outfit</Text>
                      </TouchableOpacity>
                    </View>
                  </View>

                  {/* Recent Items */}
                  <View>
                    <Text style={{ color: colors.foreground }} className="text-lg font-semibold mb-3">Recent Items</Text>
                    <View className="flex-row flex-wrap gap-2">
                      {availableItems.slice(0, 8).map((item) => (
                        <TouchableOpacity
                          key={item.id}
                          onPress={() => {
                            handleBuildOutfit();
                            addItemToOutfit(item);
                          }}
                          style={{ backgroundColor: colors.secondary }}
                          className="w-[23%] aspect-square rounded-xl overflow-hidden"
                        >
                          {item.imageUrl ? (
                            <Image
                              source={{ 
                                uri: item.imageUrl,
                                headers: {
                                  Authorization: `Bearer ${getAccessToken()}`
                                }
                              }}
                              style={{ width: '100%', height: '100%' }}
                              resizeMode="cover"
                            />
                          ) : (
                            <View className="flex-1 items-center justify-center">
                              <ImageIcon size={20} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                            </View>
                          )}
                        </TouchableOpacity>
                      ))}
                    </View>
                  </View>
                </>
              ) : (
                <>
                  {/* Building Mode */}
                  <View className="gap-4">
                    {/* Current Outfit */}
                    <View
                      style={{
                        backgroundColor: colors.card,
                        borderWidth: 2,
                        borderColor: colors.primary,
                      }}
                      className="rounded-2xl p-6"
                    >
                      <Text style={{ color: colors.foreground }} className="text-lg font-semibold mb-4">Current Outfit</Text>
                      {currentOutfit.length === 0 ? (
                        <Text style={{ color: colors.mutedForeground }} className="text-center py-8">
                          Add items to your outfit
                        </Text>
                      ) : (
                        <View className="gap-2">
                          {sortByLayerOrder(currentOutfit).map((item) => (
                            <View
                              key={item.id}
                              style={{ backgroundColor: colors.secondary }}
                              className="flex-row items-center justify-between p-3 rounded-xl"
                            >
                              <View>
                                <Text style={{ color: colors.foreground }} className="font-medium">{item.name}</Text>
                                <Text style={{ color: colors.mutedForeground }} className="text-xs mt-0.5">{getLayerLabel(item)}</Text>
                              </View>
                              <TouchableOpacity onPress={() => removeItemFromOutfit(item.id)}>
                                <X size={20} color={colors.foreground} />
                              </TouchableOpacity>
                            </View>
                          ))}
                        </View>
                      )}
                      {currentOutfit.length > 0 && deriveGapHints(currentOutfit).map((hint, idx) => (
                        <TouchableOpacity
                          key={idx}
                          onPress={() => { setMartGap({ label: hint.label, examples: hint.examples }); navigation.navigate('Mart'); }}
                          style={{ backgroundColor: colors.secondary, borderColor: colors.border, borderWidth: 1 }}
                          className="flex-row items-start gap-2 p-3 rounded-xl mt-2"
                        >
                          <Text style={{ color: colors.primary }} className="text-sm">💡</Text>
                          <View className="flex-1">
                            <Text style={{ color: colors.mutedForeground }} className="text-sm">{hint.message}</Text>
                            <Text style={{ color: colors.primary }} className="text-xs mt-0.5">Browse in Mart →</Text>
                          </View>
                        </TouchableOpacity>
                      ))}
                      {currentOutfit.length > 0 && (
                        <View className="gap-2 mt-4">
                          <View className="flex-row gap-2">
                            <TouchableOpacity
                              onPress={handleSaveOutfit}
                              style={{ backgroundColor: colors.primary }}
                              className="flex-1 flex-row items-center justify-center gap-2 p-3 rounded-xl"
                            >
                              <Save size={20} color={colors.primaryForeground} />
                              <Text style={{ color: colors.primaryForeground }} className="font-semibold">Save</Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                              onPress={() => Alert.alert('Share', 'Sharing outfit...')}
                              style={{
                                backgroundColor: colors.secondary,
                                borderWidth: 2,
                                borderColor: colors.border,
                              }}
                              className="flex-1 flex-row items-center justify-center gap-2 p-3 rounded-xl"
                            >
                              <Share size={20} color={colors.foreground} />
                              <Text style={{ color: colors.foreground }} className="font-semibold">Share</Text>
                            </TouchableOpacity>
                          </View>
                          <View className="flex-row gap-2">
                            <TouchableOpacity
                              onPress={handleSaveWithDate}
                              style={{
                                backgroundColor: colors.secondary,
                                borderWidth: 2,
                                borderColor: colors.border,
                              }}
                              className="flex-1 flex-row items-center justify-center gap-2 p-3 rounded-xl"
                            >
                              <Calendar size={20} color={colors.foreground} />
                              <Text style={{ color: colors.foreground }} className="font-semibold">Save & Schedule</Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                              onPress={handleVisualizeOutfit}
                              disabled={isVisualizing}
                              style={{
                                backgroundColor: isVisualizing ? colors.primary : colors.secondary,
                                borderWidth: 2,
                                borderColor: colors.border,
                                opacity: isVisualizing ? 0.9 : 1,
                              }}
                              className="flex-1 flex-row items-center justify-center gap-2 p-3 rounded-xl"
                            >
                              {isVisualizing ? (
                                <ActivityIndicator size="small" color={colors.primaryForeground} />
                              ) : (
                                <Sparkles size={20} color={colors.foreground} />
                              )}
                              <Text 
                                style={{ color: isVisualizing ? colors.primaryForeground : colors.foreground }} 
                                className="font-semibold text-xs"
                                numberOfLines={1}
                              >
                                {isVisualizing ? visualizationProgress || 'Visualizing...' : 'Visualize'}
                              </Text>
                            </TouchableOpacity>
                          </View>
                        </View>
                      )}
                    </View>

                    {/* Available Items */}
                    <View>
                      <Text style={{ color: colors.foreground }} className="text-lg font-semibold mb-3">Add Items</Text>
                      <View className="flex-row flex-wrap gap-2">
                        {availableItems.map((item) => (
                          <TouchableOpacity
                            key={item.id}
                            onPress={() => addItemToOutfit(item)}
                            disabled={currentOutfit.some((i) => i.id === item.id)}
                            style={{
                              backgroundColor: colors.secondary,
                              opacity: currentOutfit.some((i) => i.id === item.id) ? 0.5 : 1,
                              borderWidth: currentOutfit.some((i) => i.id === item.id) ? 2 : 0,
                              borderColor: colors.primary,
                            }}
                            className="w-[31%] aspect-square rounded-xl overflow-hidden"
                          >
                            {item.imageUrl ? (
                              <Image
                                source={{ 
                                  uri: item.imageUrl,
                                  headers: {
                                    Authorization: `Bearer ${getAccessToken()}`
                                  }
                                }}
                                style={{ width: '100%', height: '100%' }}
                                resizeMode="cover"
                              />
                            ) : (
                              <View className="flex-1 items-center justify-center">
                                <ImageIcon size={24} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                                <Text
                                  style={{ color: colors.mutedForeground }}
                                  className="text-xs text-center px-2 mt-1 opacity-60"
                                >
                                  {item.name}
                                </Text>
                              </View>
                            )}
                          </TouchableOpacity>
                        ))}
                      </View>
                    </View>
                  </View>
                </>
              )}
            </View>
          )}

          {!isLoading && !error && activeTab === 'calendar' && (
            <View className="gap-6 pb-8">
              <View
                style={{
                  backgroundColor: colors.card,
                  borderWidth: 1,
                  borderColor: colors.border,
                }}
                className="rounded-2xl p-4"
              >
                <Text style={{ color: colors.foreground }} className="text-center mb-4 font-semibold">November 2025</Text>
                <View className="gap-2">
                  <View className="flex-row justify-between">
                    {['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map((day) => (
                      <Text key={day} style={{ color: colors.mutedForeground }} className="w-10 text-center">
                        {day}
                      </Text>
                    ))}
                  </View>
                  {[...Array(5)].map((_, weekIndex) => (
                    <View key={weekIndex} className="flex-row justify-between">
                      {[...Array(7)].map((_, dayIndex) => {
                        const dayNum = weekIndex * 7 + dayIndex - 2;
                        const isSelected = dayNum === 18;
                        return (
                          <TouchableOpacity
                            key={dayIndex}
                            onPress={() => {
                              if (dayNum > 0 && dayNum <= 30) {
                                setSelectedDate(new Date(2025, 10, dayNum));
                              }
                            }}
                            style={{
                              backgroundColor: isSelected ? colors.primary : 'transparent',
                            }}
                            className="w-10 h-10 items-center justify-center rounded-full"
                          >
                            <Text
                              style={{
                                color: isSelected
                                  ? colors.primaryForeground
                                  : dayNum > 0 && dayNum <= 30
                                  ? colors.foreground
                                  : colors.mutedForeground,
                                fontWeight: isSelected ? 'bold' : 'normal',
                                opacity: dayNum > 0 && dayNum <= 30 ? 1 : 0.3,
                              }}
                            >
                              {dayNum > 0 && dayNum <= 30 ? dayNum : ''}
                            </Text>
                          </TouchableOpacity>
                        );
                      })}
                    </View>
                  ))}
                </View>
              </View>

              <View>
                <Text style={{ color: colors.foreground }} className="text-lg font-semibold mb-3">
                  {selectedDate ? selectedDate.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }) : 'Monday, November 18'}
                </Text>
                {(() => {
                  const outfit = getScheduledOutfitForDate(selectedDate || new Date(2025, 10, 18));
                  return outfit ? (
                    <View
                      style={{
                        backgroundColor: colors.card,
                        borderWidth: 2,
                        borderColor: colors.border,
                      }}
                      className="p-4 rounded-2xl"
                    >
                      <View className="flex-row items-center justify-between mb-3">
                        <Text style={{ color: colors.foreground }} className="font-semibold text-lg">{outfit.name}</Text>
                        <TouchableOpacity
                          onPress={() => removeScheduledOutfit(selectedDate || new Date(2025, 10, 18))}
                        >
                          <X size={20} color={colors.foreground} />
                        </TouchableOpacity>
                      </View>
                      <Text style={{ color: colors.mutedForeground }} className="mb-2">{outfit.items?.length || 0} items</Text>
                      <View className="gap-2">
                        {(outfit.items || []).map((item, idx) => (
                          <View
                            key={idx}
                            style={{ backgroundColor: colors.secondary }}
                            className="p-3 rounded-xl"
                          >
                            <Text style={{ color: colors.foreground }}>{item.name}</Text>
                          </View>
                        ))}
                      </View>
                    </View>
                  ) : (
                    <View
                      style={{
                        borderWidth: 2,
                        borderColor: colors.border,
                        borderStyle: 'dashed',
                      }}
                      className="p-4 rounded-2xl items-center"
                    >
                      <Calendar size={48} color={colors.mutedForeground} style={{ marginBottom: 16 }} />
                      <Text style={{ color: colors.mutedForeground }} className="mb-4">No outfits scheduled for this day</Text>
                      <TouchableOpacity
                        onPress={() => setShowScheduleDialog(true)}
                        style={{ backgroundColor: colors.primary }}
                        className="rounded-full px-6 py-3"
                      >
                        <Text style={{ color: colors.primaryForeground }} className="font-semibold">Schedule an Outfit</Text>
                      </TouchableOpacity>
                    </View>
                  );
                })()}
              </View>
            </View>
          )}

          {!isLoading && !error && activeTab === 'saved' && (
            <View className="gap-3 pb-8">
              {savedOutfits.length === 0 ? (
                <View className="items-center justify-center py-20">
                  <Text style={{ color: colors.mutedForeground }} className="text-center text-lg">
                    No saved outfits yet
                  </Text>
                  <Text style={{ color: colors.mutedForeground }} className="text-center mt-2">
                    Build your first outfit to get started!
                  </Text>
                </View>
              ) : (
                savedOutfits.map((outfit, index) => (
                <Animated.View
                  key={outfit.id}
                  entering={FadeIn.delay(index * 100)}
                >
                  <TouchableOpacity
                    onPress={() => handleViewOutfitDetails(outfit)}
                    style={{
                      backgroundColor: colors.card,
                      borderWidth: 2,
                      borderColor: colors.border,
                    }}
                    className="p-4 rounded-2xl"
                  >
                    {/* Delete Button */}
                    <TouchableOpacity
                      onPress={(e) => {
                        e.stopPropagation();
                        handleDeleteOutfit(outfit.id, outfit.name);
                      }}
                      style={{
                        position: 'absolute',
                        top: 12,
                        right: 12,
                        zIndex: 10,
                        backgroundColor: colors.destructive,
                        borderRadius: 8,
                        padding: 8,
                      }}
                    >
                      <Trash2 size={16} color="white" />
                    </TouchableOpacity>

                    <View className="flex-row gap-4">
                      {/* Preview Image */}
                      {outfit.previewImageUrl ? (
                        <View
                          style={{ backgroundColor: colors.secondary }}
                          className="w-24 h-32 rounded-xl overflow-hidden"
                        >
                          <Image
                            source={{ 
                              uri: outfit.previewImageUrl,
                              headers: {
                                Authorization: `Bearer ${getAccessToken()}`
                              }
                            }}
                            style={{ width: '100%', height: '100%' }}
                            resizeMode="cover"
                          />
                        </View>
                      ) : (
                        <View
                          style={{ backgroundColor: colors.secondary }}
                          className="w-24 h-32 rounded-xl overflow-hidden flex-row"
                        >
                          {outfit.items?.slice(0, 3).map((item, i) => (
                            <View
                              key={i}
                              style={{ backgroundColor: colors.secondary }}
                              className="flex-1"
                            >
                              {item.imageUrl ? (
                                <Image
                                  source={{ 
                                    uri: item.imageUrl,
                                    headers: {
                                      Authorization: `Bearer ${getAccessToken()}`
                                    }
                                  }}
                                  style={{ width: '100%', height: '100%' }}
                                  resizeMode="cover"
                                />
                              ) : (
                                <View className="flex-1 items-center justify-center">
                                  <ImageIcon size={12} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                                </View>
                              )}
                            </View>
                          ))}
                        </View>
                      )}
                      
                      {/* Outfit Info */}
                      <View className="flex-1">
                        <Text style={{ color: colors.foreground }} className="font-semibold mb-1">{outfit.name}</Text>
                        <Text style={{ color: colors.mutedForeground }}>{outfit.items?.length || 0} items</Text>
                        <Text style={{ color: colors.mutedForeground }} className="text-xs mt-1">
                          {outfit.items?.slice(0, 2).map(i => i.name).join(', ')}{(outfit.items?.length || 0) > 2 ? '...' : ''}
                        </Text>
                      </View>
                    </View>
                  </TouchableOpacity>
                </Animated.View>
                ))
              )}
            </View>
          )}
        </ScrollView>

        {/* Save Outfit Dialog */}
        <Dialog visible={showSaveDialog} onClose={() => setShowSaveDialog(false)} title="Save Outfit">
          <View className="gap-4">
            <Text style={{ color: colors.foreground }}>Give your outfit a name:</Text>
            <TextInput
              value={outfitName}
              onChangeText={setOutfitName}
              placeholder="e.g., Date Night"
              placeholderTextColor={colors.mutedForeground}
              style={{
                backgroundColor: colors.secondary,
                color: colors.foreground,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="p-4 rounded-xl"
            />
            <View className="flex-row gap-3">
              <TouchableOpacity
                onPress={() => setShowSaveDialog(false)}
                style={{ backgroundColor: colors.secondary }}
                className="flex-1 p-4 rounded-xl items-center"
              >
                <Text style={{ color: colors.foreground }} className="font-semibold">Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={confirmSaveOutfit}
                style={{ backgroundColor: colors.primary }}
                className="flex-1 p-4 rounded-xl items-center"
              >
                <Text style={{ color: colors.primaryForeground }} className="font-semibold">Save</Text>
              </TouchableOpacity>
            </View>
          </View>
        </Dialog>

        {/* Save with Date Dialog */}
        <Dialog visible={showSaveWithDateDialog} onClose={() => setShowSaveWithDateDialog(false)} title="Save & Schedule Outfit">
          <View className="gap-4">
            <Text style={{ color: colors.foreground }}>Give your outfit a name:</Text>
            <TextInput
              value={outfitName}
              onChangeText={setOutfitName}
              placeholder="e.g., Date Night"
              placeholderTextColor={colors.mutedForeground}
              style={{
                backgroundColor: colors.secondary,
                color: colors.foreground,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="p-4 rounded-xl"
            />
            <Text style={{ color: colors.foreground }}>Select a date:</Text>
            <View
              style={{
                backgroundColor: colors.card,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="rounded-2xl p-4"
            >
              <Text style={{ color: colors.foreground }} className="text-center mb-4 font-semibold">November 2025</Text>
              <View className="gap-2">
                <View className="flex-row justify-between">
                  {['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map((day) => (
                    <Text key={day} style={{ color: colors.mutedForeground }} className="w-10 text-center">
                      {day}
                    </Text>
                  ))}
                </View>
                {[...Array(5)].map((_, weekIndex) => (
                  <View key={weekIndex} className="flex-row justify-between">
                    {[...Array(7)].map((_, dayIndex) => {
                      const dayNum = weekIndex * 7 + dayIndex - 2;
                      const isSelected = dayNum === 18;
                      return (
                        <TouchableOpacity
                          key={dayIndex}
                          onPress={() => {
                            if (dayNum > 0 && dayNum <= 30) {
                              confirmSaveWithDate(new Date(2025, 10, dayNum));
                            }
                          }}
                          style={{
                            backgroundColor: isSelected ? colors.primary : 'transparent',
                          }}
                          className="w-10 h-10 items-center justify-center rounded-full"
                        >
                          <Text
                            style={{
                              color: isSelected
                                ? colors.primaryForeground
                                : dayNum > 0 && dayNum <= 30
                                ? colors.foreground
                                : colors.mutedForeground,
                              fontWeight: isSelected ? 'bold' : 'normal',
                              opacity: dayNum > 0 && dayNum <= 30 ? 1 : 0.3,
                            }}
                          >
                            {dayNum > 0 && dayNum <= 30 ? dayNum : ''}
                          </Text>
                        </TouchableOpacity>
                      );
                    })}
                  </View>
                ))}
              </View>
            </View>
          </View>
        </Dialog>

        {/* Outfit Detail Dialog */}
        <Dialog visible={showOutfitDetailDialog} onClose={() => setShowOutfitDetailDialog(false)} title={selectedOutfit?.name || 'Outfit Details'}>
          {selectedOutfit && (
            <View className="gap-4">
              <View
                style={{
                  backgroundColor: colors.secondary,
                  borderWidth: 1,
                  borderColor: colors.border,
                }}
                className="rounded-2xl p-4"
              >
                <View className="flex-row flex-wrap gap-2 justify-center">
                  {(selectedOutfit.items || []).slice(0, 4).map((item, idx) => (
                    <View
                      key={idx}
                      style={{ backgroundColor: colors.card }}
                      className="w-[45%] aspect-[3/4] rounded-xl overflow-hidden"
                    >
                      {item.imageUrl ? (
                        <Image
                          source={{ 
                            uri: item.imageUrl,
                            headers: {
                              Authorization: `Bearer ${getAccessToken()}`
                            }
                          }}
                          style={{ width: '100%', height: '100%' }}
                          resizeMode="cover"
                        />
                      ) : (
                        <View className="flex-1 items-center justify-center">
                          <ImageIcon size={32} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                        </View>
                      )}
                    </View>
                  ))}
                  {(!selectedOutfit.items || selectedOutfit.items.length === 0) && (
                    <View className="flex-1 items-center justify-center py-8">
                      <ImageIcon size={48} color={colors.mutedForeground} style={{ opacity: 0.2 }} />
                      <Text style={{ color: colors.mutedForeground }} className="mt-2">No items</Text>
                    </View>
                  )}
                </View>
              </View>
              <View>
                <Text style={{ color: colors.foreground }} className="font-semibold mb-2">{selectedOutfit.items?.length || 0} Items</Text>
                <View className="gap-2">
                  {(selectedOutfit.items || []).map((item, idx) => (
                    <View
                      key={idx}
                      style={{ backgroundColor: colors.secondary }}
                      className="flex-row items-center p-3 rounded-xl gap-3"
                    >
                      <View
                        style={{ backgroundColor: colors.card }}
                        className="w-12 h-12 rounded-lg overflow-hidden"
                      >
                        {item.imageUrl ? (
                          <Image
                            source={{ 
                              uri: item.imageUrl,
                              headers: {
                                Authorization: `Bearer ${getAccessToken()}`
                              }
                            }}
                            style={{ width: '100%', height: '100%' }}
                            resizeMode="cover"
                          />
                        ) : (
                          <View className="flex-1 items-center justify-center">
                            <ImageIcon size={20} color={colors.mutedForeground} style={{ opacity: 0.3 }} />
                          </View>
                        )}
                      </View>
                      <View className="flex-1">
                        <Text style={{ color: colors.foreground }}>{item.name}</Text>
                        <Text style={{ color: colors.mutedForeground }} className="text-sm">{item.category}</Text>
                      </View>
                    </View>
                  ))}
                </View>
              </View>
              <View className="flex-row gap-3">
                <TouchableOpacity
                  onPress={() => {
                    setShowOutfitDetailDialog(false);
                    setSelectedOutfit(selectedOutfit);
                    setShowScheduleWithCalendarDialog(true);
                  }}
                  style={{
                    backgroundColor: colors.secondary,
                    borderWidth: 2,
                    borderColor: colors.border,
                  }}
                  className="flex-1 flex-row items-center justify-center gap-2 p-4 rounded-xl"
                >
                  <Calendar size={20} color={colors.foreground} />
                  <Text style={{ color: colors.foreground }} className="font-semibold">Schedule</Text>
                </TouchableOpacity>
                <TouchableOpacity
                  onPress={() => Alert.alert('Share', `Sharing "${selectedOutfit.name}"...`)}
                  style={{
                    backgroundColor: colors.secondary,
                    borderWidth: 2,
                    borderColor: colors.border,
                  }}
                  className="flex-1 flex-row items-center justify-center gap-2 p-4 rounded-xl"
                >
                  <Share size={20} color={colors.foreground} />
                  <Text style={{ color: colors.foreground }} className="font-semibold">Share</Text>
                </TouchableOpacity>
              </View>
            </View>
          )}
        </Dialog>

        {/* Schedule Dialog */}
        <Dialog visible={showScheduleDialog} onClose={() => setShowScheduleDialog(false)} title="Schedule Outfit">
          <View className="gap-4">
            <Text style={{ color: colors.foreground }}>Select an outfit to schedule:</Text>
            <ScrollView className="max-h-60" showsVerticalScrollIndicator={false}>
              {savedOutfits.map((outfit) => (
                <TouchableOpacity
                  key={outfit.id}
                  onPress={() => {
                    handleScheduleOutfit(outfit, selectedDate || new Date());
                  }}
                  style={{
                    backgroundColor: colors.secondary,
                    borderWidth: 1,
                    borderColor: colors.border,
                  }}
                  className="p-4 rounded-xl mb-2"
                >
                  <Text style={{ color: colors.foreground }} className="font-medium">{outfit.name}</Text>
                  <Text style={{ color: colors.mutedForeground }} className="text-sm">{outfit.items?.length || 0} items</Text>
                </TouchableOpacity>
              ))}
            </ScrollView>
          </View>
        </Dialog>

        {/* Schedule with Calendar Dialog */}
        <Dialog visible={showScheduleWithCalendarDialog} onClose={() => setShowScheduleWithCalendarDialog(false)} title="Schedule Outfit">
          <View className="gap-4">
            <Text style={{ color: colors.foreground }}>Select a date to schedule "{selectedOutfit?.name}":</Text>
            <View
              style={{
                backgroundColor: colors.card,
                borderWidth: 1,
                borderColor: colors.border,
              }}
              className="rounded-2xl p-4"
            >
              <Text style={{ color: colors.foreground }} className="text-center mb-4 font-semibold">November 2025</Text>
              <View className="gap-2">
                <View className="flex-row justify-between">
                  {['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map((day) => (
                    <Text key={day} style={{ color: colors.mutedForeground }} className="w-10 text-center">
                      {day}
                    </Text>
                  ))}
                </View>
                {[...Array(5)].map((_, weekIndex) => (
                  <View key={weekIndex} className="flex-row justify-between">
                    {[...Array(7)].map((_, dayIndex) => {
                      const dayNum = weekIndex * 7 + dayIndex - 2;
                      const isSelected = dayNum === 18;
                      return (
                        <TouchableOpacity
                          key={dayIndex}
                          onPress={() => {
                            if (dayNum > 0 && dayNum <= 30) {
                              handleScheduleWithCalendar(new Date(2025, 10, dayNum));
                            }
                          }}
                          style={{
                            backgroundColor: isSelected ? colors.primary : 'transparent',
                          }}
                          className="w-10 h-10 items-center justify-center rounded-full"
                        >
                          <Text
                            style={{
                              color: isSelected
                                ? colors.primaryForeground
                                : dayNum > 0 && dayNum <= 30
                                ? colors.foreground
                                : colors.mutedForeground,
                              fontWeight: isSelected ? 'bold' : 'normal',
                              opacity: dayNum > 0 && dayNum <= 30 ? 1 : 0.3,
                            }}
                          >
                            {dayNum > 0 && dayNum <= 30 ? dayNum : ''}
                          </Text>
                        </TouchableOpacity>
                      );
                    })}
                  </View>
                ))}
              </View>
            </View>
          </View>
        </Dialog>

        {/* Visualization Dialog */}
        <Dialog 
          visible={showVisualizationDialog} 
          onClose={() => {
            setShowVisualizationDialog(false);
            setVisualizationImage(null);
          }} 
          title="Outfit Visualization"
        >
          <View className="gap-4">
            <Text style={{ color: colors.foreground }} className="text-center">
              AI-generated visualization of your outfit
            </Text>
            {visualizationImage && (
              <View
                style={{
                  backgroundColor: colors.card,
                  borderWidth: 1,
                  borderColor: colors.border,
                }}
                className="rounded-2xl overflow-hidden"
              >
                <Image
                  source={{ uri: visualizationImage }}
                  style={{ width: '100%', aspectRatio: 1 }}
                  resizeMode="contain"
                />
              </View>
            )}
            <View className="flex-row gap-3">
              <TouchableOpacity
                onPress={() => {
                  setShowVisualizationDialog(false);
                  setVisualizationImage(null);
                }}
                style={{ backgroundColor: colors.secondary }}
                className="flex-1 p-4 rounded-xl items-center"
              >
                <Text style={{ color: colors.foreground }} className="font-semibold">Close</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => Alert.alert('Share', 'Sharing visualization...')}
                style={{ backgroundColor: colors.primary }}
                className="flex-1 p-4 rounded-xl items-center"
              >
                <Text style={{ color: colors.primaryForeground }} className="font-semibold">Share</Text>
              </TouchableOpacity>
            </View>
          </View>
        </Dialog>
      </SafeAreaView>
    </View>
  );
}
