/**
 * =============================================================================
 * CLOSET COMPONENT
 * =============================================================================
 * 
 * Displays the user's clothing closet with filtering, sorting, and item management.
 * Integrated with backend API for real-time data.
 * 
 * API Endpoints Used:
 * - GET /api/closet/items - Fetch items with filters
 * - PUT /api/closet/items/:id/favorite - Toggle favorite
 * - DELETE /api/closet/items/:id - Delete item
 * 
 * =============================================================================
 */

import { useState, useEffect, useCallback } from "react";
import { Plus, Filter, Heart, Menu, Loader2 } from "lucide-react";
import { Button } from "./ui/button";
import { Tabs, TabsList, TabsTrigger } from "./ui/tabs";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "./ui/select";
import { motion } from "motion/react";
import { AddItemDialog } from "./AddItemDialog";
import { FilterDialog } from "./FilterDialog";
import { toast } from "sonner";

// API imports
import { useClosetItems, useToggleFavorite } from "../services/hooks/useApi";
import type { ClothingItem, ClothingCategory, ClothingItemFilters } from "../types/api.types";

interface ClosetProps {
  onMenuClick: () => void;
}

/**
 * Closet component for managing user's wardrobe
 * 
 * Features:
 * - Category-based filtering (all, tops, dresses, bottoms, outerwear, accessories)
 * - Sorting options (recently worn, recommended, seasonal, by color)
 * - Add new items via camera or gallery
 * - Toggle favorites
 * - Filter dialog for advanced filtering
 */
export function Closet({ onMenuClick }: ClosetProps) {
  // ==========================================================================
  // STATE
  // ==========================================================================
  
  const [activeTab, setActiveTab] = useState<string>("all");
  const [sortBy, setSortBy] = useState<string>("recent");
  const [showAddDialog, setShowAddDialog] = useState(false);
  const [showFilterDialog, setShowFilterDialog] = useState(false);
  const [appliedFilters, setAppliedFilters] = useState<ClothingItemFilters>({});
  
  // ==========================================================================
  // API HOOKS
  // ==========================================================================
  
  /**
   * Fetch closet items with current filters
   * 
   * API: GET /api/closet/items
   * 
   * Query Parameters:
   * - categories[]: Filter by category
   * - sortBy: 'recent' | 'recommended' | 'seasonal' | 'color'
   * - ...additional filters from FilterDialog
   */
  const { 
    items, 
    isLoading, 
    error, 
    refetch,
    setFilters 
  } = useClosetItems({
    categories: activeTab !== "all" ? [activeTab as ClothingCategory] : undefined,
    sortBy: sortBy as ClothingItemFilters['sortBy'],
    ...appliedFilters,
  });
  
  /**
   * Toggle favorite mutation
   * 
   * API: PUT /api/closet/items/:id/favorite
   * Body: { isFavorite: boolean }
   */
  const toggleFavoriteMutation = useToggleFavorite();
  
  // ==========================================================================
  // EFFECTS
  // ==========================================================================
  
  // Update filters when tab or sort changes
  useEffect(() => {
    setFilters({
      categories: activeTab !== "all" ? [activeTab as ClothingCategory] : undefined,
      sortBy: sortBy as ClothingItemFilters['sortBy'],
      ...appliedFilters,
    });
  }, [activeTab, sortBy, appliedFilters, setFilters]);
  
  // ==========================================================================
  // HANDLERS
  // ==========================================================================
  
  /**
   * Handle toggling favorite status of an item
   */
  const handleToggleFavorite = useCallback(async (item: ClothingItem) => {
    try {
      await toggleFavoriteMutation.mutate({
        id: item.id,
        isFavorite: !item.isFavorite,
      });
      
      // Show feedback
      if (item.isFavorite) {
        toast.info("Removed from favorites");
      } else {
        toast.success("Added to favorites");
      }
      
      // Refetch to update UI
      refetch();
    } catch (err) {
      toast.error("Failed to update favorite status");
    }
  }, [toggleFavoriteMutation, refetch]);
  
  /**
   * Handle successful item addition
   */
  const handleItemAdded = useCallback(() => {
    toast.success("Item successfully added!");
    refetch();
  }, [refetch]);
  
  /**
   * Handle filter application from FilterDialog
   */
  const handleApplyFilters = useCallback((filters: ClothingItemFilters) => {
    setAppliedFilters(filters);
    toast.success("Filters applied!");
  }, []);
  
  /**
   * Handle clearing all filters
   */
  const handleClearFilters = useCallback(() => {
    setAppliedFilters({});
    setActiveTab("all");
    toast.info("Filters cleared");
  }, []);
  
  // ==========================================================================
  // RENDER
  // ==========================================================================
  
  return (
    <div className="min-h-screen bg-background">
      {/* Header */}
      <div className="sticky top-0 bg-background border-b border-border z-10 pb-4">
        <div className="flex items-center justify-between p-4">
          <Button
            variant="ghost"
            size="icon"
            onClick={onMenuClick}
            className="rounded-full"
          >
            <Menu className="h-6 w-6" />
          </Button>
          <h1 className="text-foreground">Closet</h1>
          <Button
            variant="ghost"
            size="icon"
            className="rounded-full"
            onClick={() => setShowFilterDialog(true)}
          >
            <Filter className="h-5 w-5" />
          </Button>
        </div>

        {/* Category Tabs */}
        <div className="px-4">
          <Tabs value={activeTab} onValueChange={setActiveTab} className="w-full">
            <TabsList className="w-full justify-start overflow-x-auto bg-transparent gap-2 h-auto p-0">
              <TabsTrigger value="all" className="rounded-full px-4">All</TabsTrigger>
              <TabsTrigger value="tops" className="rounded-full px-4">Tops</TabsTrigger>
              <TabsTrigger value="dresses" className="rounded-full px-4">Dresses</TabsTrigger>
              <TabsTrigger value="bottoms" className="rounded-full px-4">Bottoms</TabsTrigger>
              <TabsTrigger value="outerwear" className="rounded-full px-4">Outerwear</TabsTrigger>
              <TabsTrigger value="accessories" className="rounded-full px-4">Accessories</TabsTrigger>
            </TabsList>
          </Tabs>
        </div>

        {/* Sort Dropdown */}
        <div className="px-4 mt-4">
          <Select value={sortBy} onValueChange={setSortBy}>
            <SelectTrigger className="w-full rounded-xl border-gray-200">
              <SelectValue placeholder="Sort by" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="recent">Recently Worn</SelectItem>
              <SelectItem value="recommended">Recommended</SelectItem>
              <SelectItem value="seasonal">Seasonal</SelectItem>
              <SelectItem value="color">By Color</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Items Grid */}
      <div className="p-4">
        {/* Loading State */}
        {isLoading && (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="h-8 w-8 animate-spin text-[#A2A7F2]" />
          </div>
        )}
        
        {/* Error State */}
        {error && !isLoading && (
          <div className="text-center py-12">
            <p className="text-red-500 mb-4">Failed to load items</p>
            <Button onClick={() => refetch()} variant="outline">
              Try Again
            </Button>
          </div>
        )}
        
        {/* Empty State */}
        {!isLoading && !error && items.length === 0 && (
          <div className="text-center py-12">
            <p className="text-muted-foreground mb-4">
              {activeTab === "all" 
                ? "Your closet is empty. Add your first item!" 
                : `No ${activeTab} items found.`}
            </p>
            <Button 
              onClick={() => setShowAddDialog(true)}
              className="rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3]"
            >
              <Plus className="h-4 w-4 mr-2" />
              Add Item
            </Button>
          </div>
        )}
        
        {/* Items Grid */}
        {!isLoading && !error && items.length > 0 && (
          <div className="grid grid-cols-2 gap-3">
            {items.map((item, index) => (
              <motion.div
                key={item.id}
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: index * 0.05 }}
                className="relative"
              >
                {/* Item Image */}
                <div className="aspect-[4/5] rounded-2xl bg-gradient-to-br from-gray-100 to-gray-200 overflow-hidden">
                  {item.imageUrl ? (
                    <img 
                      src={item.imageUrl} 
                      alt={item.name}
                      className="w-full h-full object-cover"
                      loading="lazy"
                    />
                  ) : (
                    <div className="w-full h-full flex items-center justify-center text-gray-400">
                      {item.name}
                    </div>
                  )}
                </div>
                
                {/* Favorite Button */}
                <button 
                  className="absolute top-3 right-3 p-2 rounded-full bg-white/90 backdrop-blur-sm shadow-sm hover:bg-white transition-all"
                  onClick={() => handleToggleFavorite(item)}
                  disabled={toggleFavoriteMutation.isLoading}
                >
                  <Heart 
                    className={`h-4 w-4 transition-colors ${
                      item.isFavorite 
                        ? "fill-[#A2A7F2] text-[#A2A7F2]" 
                        : "text-muted-foreground"
                    }`} 
                  />
                </button>
                
                {/* Item Info */}
                <div className="mt-2">
                  <p className="text-foreground">{item.name}</p>
                  <p className="text-muted-foreground text-sm">{item.primaryColor}</p>
                </div>
              </motion.div>
            ))}
          </div>
        )}
      </div>

      {/* Floating Add Button */}
      <motion.div
        className="fixed bottom-6 right-6"
        initial={{ scale: 0 }}
        animate={{ scale: 1 }}
        transition={{ delay: 0.3, type: "spring" }}
      >
        <Button
          size="lg"
          className="rounded-full h-14 w-14 bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3] shadow-lg"
          onClick={() => setShowAddDialog(true)}
        >
          <Plus className="h-6 w-6" />
        </Button>
      </motion.div>

      {/* Dialogs */}
      <AddItemDialog 
        open={showAddDialog} 
        onOpenChange={setShowAddDialog}
        onItemAdded={handleItemAdded}
      />
      <FilterDialog 
        open={showFilterDialog} 
        onOpenChange={setShowFilterDialog}
        onApplyFilters={handleApplyFilters}
        onClearFilters={handleClearFilters}
        currentFilters={appliedFilters}
      />
    </div>
  );
}
