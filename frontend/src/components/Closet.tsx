import { useState } from "react";
import { Plus, Filter, Heart, Menu } from "lucide-react";
import { Button } from "./ui/button";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "./ui/tabs";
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
import { toast } from "sonner@2.0.3";

interface ClosetProps {
  onMenuClick: () => void;
}

export function Closet({ onMenuClick }: ClosetProps) {
  const [activeTab, setActiveTab] = useState("all");
  const [sortBy, setSortBy] = useState("recent");
  const [showAddDialog, setShowAddDialog] = useState(false);
  const [showFilterDialog, setShowFilterDialog] = useState(false);
  const [favorites, setFavorites] = useState<number[]>([]);

  // Mock closet items
  const mockItems = [
    { id: 1, name: "Black Blazer", category: "outerwear", color: "Black", image: "blazer" },
    { id: 2, name: "White Tee", category: "tops", color: "White", image: "tee" },
    { id: 3, name: "Blue Jeans", category: "bottoms", color: "Blue", image: "jeans" },
    { id: 4, name: "Floral Dress", category: "dresses", color: "Pink", image: "dress" },
    { id: 5, name: "Leather Jacket", category: "outerwear", color: "Brown", image: "jacket" },
    { id: 6, name: "Silk Blouse", category: "tops", color: "Beige", image: "blouse" },
    { id: 7, name: "Wide Pants", category: "bottoms", color: "Gray", image: "pants" },
    { id: 8, name: "Sneakers", category: "accessories", color: "White", image: "shoes" },
  ];

  const filteredItems = activeTab === "all" 
    ? mockItems 
    : mockItems.filter(item => item.category === activeTab);

  const toggleFavorite = (itemId: number) => {
    if (favorites.includes(itemId)) {
      setFavorites(favorites.filter(id => id !== itemId));
    } else {
      setFavorites([...favorites, itemId]);
    }
  };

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

        {/* Tabs */}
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

        {/* Sort */}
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

      {/* Grid */}
      <div className="p-4">
        <div className="grid grid-cols-2 gap-3">
          {filteredItems.map((item, index) => (
            <motion.div
              key={item.id}
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: index * 0.05 }}
              className="relative"
            >
              <div className="aspect-[4/5] rounded-2xl bg-gradient-to-br from-gray-100 to-gray-200 overflow-hidden">
                <div className="w-full h-full flex items-center justify-center text-gray-400">
                  {item.name}
                </div>
              </div>
              <button 
                className="absolute top-3 right-3 p-2 rounded-full bg-white/90 backdrop-blur-sm shadow-sm hover:bg-white transition-all"
                onClick={() => toggleFavorite(item.id)}
              >
                <Heart 
                  className={`h-4 w-4 transition-colors ${
                    favorites.includes(item.id) 
                      ? "fill-[#A2A7F2] text-[#A2A7F2]" 
                      : "text-muted-foreground"
                  }`} 
                />
              </button>
              <div className="mt-2">
                <p className="text-foreground">{item.name}</p>
                <p className="text-muted-foreground">{item.color}</p>
              </div>
            </motion.div>
          ))}
        </div>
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
        onItemAdded={() => toast.success("Item successfully added!")}
      />
      <FilterDialog 
        open={showFilterDialog} 
        onOpenChange={setShowFilterDialog}
      />
    </div>
  );
}