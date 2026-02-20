import { useState } from "react";
import { Menu, Shuffle, Scan } from "lucide-react";
import { Button } from "./ui/button";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "./ui/tabs";
import { motion } from "motion/react";
import { OutfitBuilder } from "./OutfitBuilder";
import { Calendar } from "./ui/calendar";
import { toast } from "sonner@2.0.3";

interface OutfitLabProps {
  onMenuClick: () => void;
}

export function OutfitLab({ onMenuClick }: OutfitLabProps) {
  const [activeTab, setActiveTab] = useState("build");
  const [showBuilder, setShowBuilder] = useState(false);
  const [builderMode, setBuilderMode] = useState<"ai" | "random" | "manual">("ai");
  const [selectedDate, setSelectedDate] = useState<Date | undefined>(new Date());

  // Mock saved outfits
  const mockOutfits = [
    { id: 1, name: "Office Chic", items: 3 },
    { id: 2, name: "Weekend Casual", items: 4 },
    { id: 3, name: "Date Night", items: 5 },
    { id: 4, name: "Brunch Vibes", items: 3 },
  ];

  // Mock scheduled outfits
  const scheduledOutfits: { [key: string]: { id: number; name: string; items: number }[] } = {
    "2025-11-15": [{ id: 1, name: "Office Chic", items: 3 }],
    "2025-11-16": [{ id: 2, name: "Weekend Casual", items: 4 }],
    "2025-11-18": [{ id: 3, name: "Date Night", items: 5 }],
  };

  const getOutfitsForDate = (date: Date | undefined) => {
    if (!date) return [];
    const dateStr = date.toISOString().split('T')[0];
    return scheduledOutfits[dateStr] || [];
  };

  return (
    <div className="min-h-screen bg-background">
      {/* Header */}
      <div className="sticky top-0 bg-background border-b border-border z-10">
        <div className="flex items-center justify-between p-4">
          <Button
            variant="ghost"
            size="icon"
            onClick={onMenuClick}
            className="rounded-full"
          >
            <Menu className="h-6 w-6" />
          </Button>
          <h1 className="text-foreground">Outfit Lab</h1>
          <div className="w-10" /> {/* Spacer */}
        </div>

        {/* Tabs */}
        <div className="px-4 pb-4">
          <Tabs value={activeTab} onValueChange={setActiveTab} className="w-full">
            <TabsList className="w-full bg-gray-100 rounded-2xl p-1">
              <TabsTrigger value="build" className="flex-1 rounded-xl">Build</TabsTrigger>
              <TabsTrigger value="calendar" className="flex-1 rounded-xl">Calendar</TabsTrigger>
              <TabsTrigger value="saved" className="flex-1 rounded-xl">Saved</TabsTrigger>
            </TabsList>
          </Tabs>
        </div>
      </div>

      {/* Content */}
      <div className="p-4">
        {activeTab === "build" && (
          <div className="space-y-6">
            {/* AI Tools */}
            <div className="grid grid-cols-2 gap-3">
              <button 
                className="p-4 rounded-2xl bg-gray-50 border-2 border-gray-200 hover:border-gray-300 transition-all"
                onClick={() => {
                  setBuilderMode("random");
                  setShowBuilder(true);
                }}
              >
                <Shuffle className="h-6 w-6 text-gray-600 mx-auto mb-2" />
                <div className="text-gray-700">Random</div>
              </button>
              <button 
                className="p-4 rounded-2xl bg-gray-50 border-2 border-gray-200 hover:border-gray-300 transition-all"
                onClick={() => toast.info("AR Visualization coming soon!")}
              >
                <Scan className="h-6 w-6 text-gray-600 mx-auto mb-2" />
                <div className="text-gray-700">Visualize</div>
              </button>
            </div>

            {/* Build Area */}
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-gray-900">Your Outfit</h3>
                <Button 
                  variant="ghost" 
                  className="text-[#A2A7F2] hover:text-[#8A90E5]"
                  onClick={() => toast.info("Ask Eura for outfit suggestions!")}
                >
                  Ask Eura
                </Button>
              </div>

              <div className="border-2 border-dashed border-border rounded-2xl p-8 text-center">
                <p className="text-muted-foreground mb-4">Start building your outfit</p>
                <Button 
                  className="rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3]"
                  onClick={() => {
                    setBuilderMode("manual");
                    setShowBuilder(true);
                  }}
                >
                  Build Outfit
                </Button>
              </div>

              {/* Quick Add from Closet */}
              <div>
                <h3 className="text-gray-900 dark:text-white mb-3">Recent Items</h3>
                <div className="grid grid-cols-4 gap-2">
                  {[1, 2, 3, 4, 5, 6, 7, 8].map((item) => (
                    <button
                      key={item}
                      className="aspect-square rounded-xl bg-gradient-to-br from-gray-100 to-gray-200 hover:ring-2 hover:ring-purple-400 transition-all"
                    />
                  ))}
                </div>
              </div>
            </div>
          </div>
        )}

        {activeTab === "calendar" && (
          <div className="space-y-6">
            {/* Calendar */}
            <div className="flex justify-center">
              <Calendar
                mode="single"
                selected={selectedDate}
                onSelect={setSelectedDate}
                className="rounded-2xl border shadow-sm"
              />
            </div>

            {/* Outfits for Selected Date */}
            <div>
              <h3 className="text-gray-900 mb-3">
                {selectedDate ? selectedDate.toLocaleDateString('en-US', { 
                  weekday: 'long', 
                  month: 'long', 
                  day: 'numeric' 
                }) : 'Select a date'}
              </h3>
              
              {getOutfitsForDate(selectedDate).length > 0 ? (
                <div className="space-y-3">
                  {getOutfitsForDate(selectedDate).map((outfit, index) => (
                    <motion.div
                      key={outfit.id}
                      initial={{ opacity: 0, y: 20 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ delay: index * 0.1 }}
                      className="p-4 rounded-2xl border-2 border-[#A2A7F2]/30 bg-[#A2A7F2]/10 hover:border-[#A2A7F2]/50 transition-all"
                    >
                      <div className="flex items-center justify-between">
                        <div>
                          <h3 className="text-foreground">{outfit.name}</h3>
                          <p className="text-muted-foreground">{outfit.items} items</p>
                        </div>
                        <div className="flex gap-2">
                          {[1, 2, 3].map((i) => (
                            <div
                              key={i}
                              className="w-12 h-16 rounded-lg bg-gradient-to-br from-gray-100 to-gray-200"
                            />
                          ))}
                        </div>
                      </div>
                    </motion.div>
                  ))}
                </div>
              ) : (
                <div className="p-8 rounded-2xl border-2 border-dashed border-border text-center">
                  <p className="text-muted-foreground mb-4">No outfits scheduled for this day</p>
                  <Button 
                    className="rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3]"
                    onClick={() => {
                      setBuilderMode("manual");
                      setShowBuilder(true);
                    }}
                  >
                    Schedule an Outfit
                  </Button>
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === "saved" && (
          <div className="space-y-3">
            {mockOutfits.map((outfit, index) => (
              <motion.div
                key={outfit.id}
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: index * 0.1 }}
                className="p-4 rounded-2xl border-2 border-border hover:border-[#A2A7F2]/50 transition-all cursor-pointer"
              >
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-foreground">{outfit.name}</h3>
                    <p className="text-muted-foreground">{outfit.items} items</p>
                  </div>
                  <div className="flex gap-2">
                    {[1, 2, 3].map((i) => (
                      <div
                        key={i}
                        className="w-12 h-16 rounded-lg bg-gradient-to-br from-gray-100 to-gray-200"
                      />
                    ))}
                  </div>
                </div>
              </motion.div>
            ))}
          </div>
        )}
      </div>

      {/* Outfit Builder Dialog */}
      <OutfitBuilder 
        open={showBuilder} 
        onOpenChange={setShowBuilder}
        mode={builderMode}
        selectedDate={activeTab === "calendar" ? selectedDate : undefined}
      />
    </div>
  );
}