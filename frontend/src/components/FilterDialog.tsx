import { useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "./ui/dialog";
import { Button } from "./ui/button";
import { Checkbox } from "./ui/checkbox";
import { Label } from "./ui/label";
import { toast } from "sonner@2.0.3";

interface FilterDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function FilterDialog({ open, onOpenChange }: FilterDialogProps) {
  const [selectedColors, setSelectedColors] = useState<string[]>([]);
  const [selectedOccasions, setSelectedOccasions] = useState<string[]>([]);
  const [selectedSeasons, setSelectedSeasons] = useState<string[]>([]);

  const colors = ["Black", "White", "Gray", "Brown", "Beige", "Blue", "Red", "Pink", "Green", "Yellow"];
  const occasions = ["Work", "Casual", "Formal", "Date Night", "Workout", "Travel"];
  const seasons = ["Spring", "Summer", "Fall", "Winter"];

  const toggleSelection = (value: string, selectedArray: string[], setter: (arr: string[]) => void) => {
    if (selectedArray.includes(value)) {
      setter(selectedArray.filter(item => item !== value));
    } else {
      setter([...selectedArray, value]);
    }
  };

  const handleApply = () => {
    toast.success("Filters applied!");
    onOpenChange(false);
  };

  const handleClear = () => {
    setSelectedColors([]);
    setSelectedOccasions([]);
    setSelectedSeasons([]);
    toast.info("Filters cleared");
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md max-h-[80vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Filter Items</DialogTitle>
        </DialogHeader>

        <div className="space-y-6 py-4">
          {/* Colors */}
          <div>
            <h3 className="text-gray-900 mb-3">Colors</h3>
            <div className="grid grid-cols-2 gap-2">
              {colors.map((color) => (
                <div key={color} className="flex items-center space-x-2">
                  <Checkbox
                    id={`color-${color}`}
                    checked={selectedColors.includes(color)}
                    onCheckedChange={() => toggleSelection(color, selectedColors, setSelectedColors)}
                  />
                  <Label htmlFor={`color-${color}`} className="cursor-pointer">
                    {color}
                  </Label>
                </div>
              ))}
            </div>
          </div>

          {/* Occasions */}
          <div>
            <h3 className="text-gray-900 mb-3">Occasions</h3>
            <div className="grid grid-cols-2 gap-2">
              {occasions.map((occasion) => (
                <div key={occasion} className="flex items-center space-x-2">
                  <Checkbox
                    id={`occasion-${occasion}`}
                    checked={selectedOccasions.includes(occasion)}
                    onCheckedChange={() => toggleSelection(occasion, selectedOccasions, setSelectedOccasions)}
                  />
                  <Label htmlFor={`occasion-${occasion}`} className="cursor-pointer">
                    {occasion}
                  </Label>
                </div>
              ))}
            </div>
          </div>

          {/* Seasons */}
          <div>
            <h3 className="text-gray-900 mb-3">Seasons</h3>
            <div className="grid grid-cols-2 gap-2">
              {seasons.map((season) => (
                <div key={season} className="flex items-center space-x-2">
                  <Checkbox
                    id={`season-${season}`}
                    checked={selectedSeasons.includes(season)}
                    onCheckedChange={() => toggleSelection(season, selectedSeasons, setSelectedSeasons)}
                  />
                  <Label htmlFor={`season-${season}`} className="cursor-pointer">
                    {season}
                  </Label>
                </div>
              ))}
            </div>
          </div>

          {/* Action Buttons */}
          <div className="flex gap-3 pt-4">
            <Button
              variant="outline"
              onClick={handleClear}
              className="flex-1 rounded-full"
            >
              Clear All
            </Button>
            <Button
              onClick={handleApply}
              className="flex-1 rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3]"
            >
              Apply Filters
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}