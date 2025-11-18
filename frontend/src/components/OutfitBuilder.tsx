import { useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "./ui/dialog";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Sparkles, X, Plus, Calendar as CalendarIcon } from "lucide-react";
import { toast } from "sonner@2.0.3";
import { motion, AnimatePresence } from "motion/react";
import { Calendar } from "./ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";
import { format } from "date-fns";

interface OutfitBuilderProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mode: "ai" | "random" | "manual";
  selectedDate?: Date;
}

interface OutfitItem {
  id: number;
  name: string;
  category: string;
}

export function OutfitBuilder({ open, onOpenChange, mode, selectedDate }: OutfitBuilderProps) {
  const [outfitName, setOutfitName] = useState("");
  const [selectedItems, setSelectedItems] = useState<OutfitItem[]>([]);
  const [isGenerating, setIsGenerating] = useState(false);
  const [scheduleDate, setScheduleDate] = useState<Date | undefined>(selectedDate);

  // Mock closet items
  const mockClosetItems: OutfitItem[] = [
    { id: 1, name: "Black Blazer", category: "outerwear" },
    { id: 2, name: "White Tee", category: "tops" },
    { id: 3, name: "Blue Jeans", category: "bottoms" },
    { id: 4, name: "Floral Dress", category: "dresses" },
    { id: 5, name: "Leather Jacket", category: "outerwear" },
    { id: 6, name: "Silk Blouse", category: "tops" },
  ];

  const generateOutfit = () => {
    setIsGenerating(true);
    
    setTimeout(() => {
      // Mock AI generation - select random items
      const randomItems = mockClosetItems
        .sort(() => Math.random() - 0.5)
        .slice(0, 3);
      setSelectedItems(randomItems);
      setIsGenerating(false);
    }, 2000);
  };

  const randomizeOutfit = () => {
    const randomItems = mockClosetItems
      .sort(() => Math.random() - 0.5)
      .slice(0, 3);
    setSelectedItems(randomItems);
  };

  const handleSave = () => {
    if (!outfitName) {
      toast.error("Please name your outfit");
      return;
    }
    if (selectedItems.length === 0) {
      toast.error("Please add items to your outfit");
      return;
    }

    toast.success(`"${outfitName}" saved to your outfits!`);
    onOpenChange(false);
    setOutfitName("");
    setSelectedItems([]);
    setScheduleDate(undefined);
  };

  const handleSchedule = () => {
    if (!outfitName) {
      toast.error("Please name your outfit");
      return;
    }
    if (selectedItems.length === 0) {
      toast.error("Please add items to your outfit");
      return;
    }
    if (!scheduleDate) {
      toast.error("Please select a date");
      return;
    }

    toast.success(`"${outfitName}" scheduled for ${format(scheduleDate, "MMMM d, yyyy")}!`);
    onOpenChange(false);
    setOutfitName("");
    setSelectedItems([]);
    setScheduleDate(undefined);
  };

  const removeItem = (itemId: number) => {
    setSelectedItems(selectedItems.filter(item => item.id !== itemId));
  };

  const addItem = (item: OutfitItem) => {
    if (!selectedItems.find(i => i.id === item.id)) {
      setSelectedItems([...selectedItems, item]);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md max-h-[80vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {mode === "ai" ? "AI Generate Outfit" : mode === "random" ? "Random Outfit" : "Build Outfit"}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-6 py-4">
          {/* Generate Button for AI/Random modes */}
          {(mode === "ai" || mode === "random") && selectedItems.length === 0 && (
            <div className="text-center py-8">
              <Button
                onClick={mode === "ai" ? generateOutfit : randomizeOutfit}
                disabled={isGenerating}
                className="rounded-full bg-gradient-to-r from-pink-500 to-purple-600 hover:from-pink-600 hover:to-purple-700"
                size="lg"
              >
                {isGenerating ? (
                  <>
                    <Sparkles className="mr-2 h-5 w-5 animate-spin" />
                    Generating...
                  </>
                ) : (
                  <>
                    <Sparkles className="mr-2 h-5 w-5" />
                    {mode === "ai" ? "Generate Outfit" : "Randomize Outfit"}
                  </>
                )}
              </Button>
              <p className="text-gray-500 mt-3">
                {mode === "ai" 
                  ? "Let Mira create the perfect outfit for you"
                  : "Get a random outfit combination"}
              </p>
            </div>
          )}

          {/* Selected Items */}
          {selectedItems.length > 0 && (
            <div>
              <h3 className="text-gray-900 mb-3">Your Outfit</h3>
              <div className="space-y-2">
                <AnimatePresence>
                  {selectedItems.map((item, index) => (
                    <motion.div
                      key={item.id}
                      initial={{ opacity: 0, x: -20 }}
                      animate={{ opacity: 1, x: 0 }}
                      exit={{ opacity: 0, x: 20 }}
                      transition={{ delay: index * 0.1 }}
                      className="flex items-center gap-3 p-3 rounded-xl bg-purple-50 border-2 border-purple-200"
                    >
                      <div className="w-12 h-16 rounded-lg bg-gradient-to-br from-gray-100 to-gray-200" />
                      <div className="flex-1">
                        <p className="text-gray-900">{item.name}</p>
                        <p className="text-gray-500">{item.category}</p>
                      </div>
                      <button
                        onClick={() => removeItem(item.id)}
                        className="p-1 rounded-full hover:bg-purple-200 transition-colors"
                      >
                        <X className="h-4 w-4 text-gray-600" />
                      </button>
                    </motion.div>
                  ))}
                </AnimatePresence>
              </div>

              {/* Outfit Name */}
              <div className="mt-4">
                <Input
                  placeholder="Name your outfit (e.g., Office Chic)"
                  value={outfitName}
                  onChange={(e) => setOutfitName(e.target.value)}
                  className="rounded-xl"
                />
              </div>

              {/* Schedule Date Picker */}
              <div className="mt-4">
                <Popover>
                  <PopoverTrigger asChild>
                    <Button
                      variant="outline"
                      className="w-full rounded-xl justify-start text-left"
                    >
                      <CalendarIcon className="mr-2 h-4 w-4" />
                      {scheduleDate ? format(scheduleDate, "PPP") : "Pick a date (optional)"}
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent className="w-auto p-0" align="start">
                    <Calendar
                      mode="single"
                      selected={scheduleDate}
                      onSelect={setScheduleDate}
                      initialFocus
                    />
                  </PopoverContent>
                </Popover>
              </div>
            </div>
          )}

          {/* Browse Items to Add */}
          {mode === "manual" && (
            <div>
              <h3 className="text-gray-900 mb-3">Add from Closet</h3>
              <div className="grid grid-cols-3 gap-2">
                {mockClosetItems.map((item) => (
                  <button
                    key={item.id}
                    onClick={() => addItem(item)}
                    disabled={selectedItems.some(i => i.id === item.id)}
                    className={`aspect-square rounded-xl transition-all ${
                      selectedItems.some(i => i.id === item.id)
                        ? "bg-purple-100 border-2 border-purple-400"
                        : "bg-gradient-to-br from-gray-100 to-gray-200 hover:ring-2 hover:ring-purple-400"
                    }`}
                  >
                    {selectedItems.some(i => i.id === item.id) && (
                      <div className="flex items-center justify-center h-full">
                        <div className="w-6 h-6 rounded-full bg-purple-500 flex items-center justify-center">
                          <Plus className="h-4 w-4 text-white rotate-45" />
                        </div>
                      </div>
                    )}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Action Buttons */}
          <div className="flex flex-col gap-3 pt-4">
            {selectedItems.length > 0 && (
              <div className="flex gap-3">
                <Button
                  onClick={handleSave}
                  className="flex-1 rounded-full bg-gradient-to-r from-pink-500 to-purple-600 hover:from-pink-600 hover:to-purple-700"
                >
                  Save Outfit
                </Button>
                {scheduleDate && (
                  <Button
                    onClick={handleSchedule}
                    className="flex-1 rounded-full bg-gradient-to-r from-purple-500 to-pink-600 hover:from-purple-600 hover:to-pink-700"
                  >
                    Schedule for {format(scheduleDate, "MMM d")}
                  </Button>
                )}
              </div>
            )}
            <Button
              variant="outline"
              onClick={() => {
                onOpenChange(false);
                setSelectedItems([]);
                setOutfitName("");
                setScheduleDate(undefined);
              }}
              className="w-full rounded-full"
            >
              Cancel
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
