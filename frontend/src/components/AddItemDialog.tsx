import { useState } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "./ui/dialog";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./ui/select";
import { Camera, Upload } from "lucide-react";
import { toast } from "sonner@2.0.3";

interface AddItemDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onItemAdded: () => void;
}

export function AddItemDialog({ open, onOpenChange, onItemAdded }: AddItemDialogProps) {
  const [itemName, setItemName] = useState("");
  const [category, setCategory] = useState("");
  const [color, setColor] = useState("");

  const handleSubmit = () => {
    if (!itemName || !category || !color) {
      toast.error("Please fill in all fields");
      return;
    }

    // Mock adding item
    toast.success("Item added to your closet!");
    onItemAdded();
    onOpenChange(false);
    
    // Reset form
    setItemName("");
    setCategory("");
    setColor("");
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Add Item to Closet</DialogTitle>
        </DialogHeader>

        <div className="space-y-6 py-4">
          {/* Image Upload Area */}
          <div className="space-y-3">
            <Label>Item Photo</Label>
            <div className="border-2 border-dashed border-border rounded-2xl p-8 text-center hover:border-[#A2A7F2] transition-colors cursor-pointer">
              <div className="flex flex-col items-center gap-3">
                <div className="p-4 rounded-full bg-[#A2A7F2]/10">
                  <Upload className="h-6 w-6 text-[#A2A7F2]" />
                </div>
                <div>
                  <p className="text-gray-700 mb-1">Upload or take a photo</p>
                  <p className="text-gray-500">Tap to choose</p>
                </div>
                <div className="flex gap-2 mt-2">
                  <Button variant="outline" size="sm" className="rounded-full">
                    <Camera className="h-4 w-4 mr-2" />
                    Camera
                  </Button>
                  <Button variant="outline" size="sm" className="rounded-full">
                    <Upload className="h-4 w-4 mr-2" />
                    Gallery
                  </Button>
                </div>
              </div>
            </div>
          </div>

          {/* Item Details */}
          <div className="space-y-4">
            <div>
              <Label htmlFor="item-name">Item Name</Label>
              <Input
                id="item-name"
                placeholder="e.g., Black Leather Jacket"
                value={itemName}
                onChange={(e) => setItemName(e.target.value)}
                className="rounded-xl mt-2"
              />
            </div>

            <div>
              <Label htmlFor="category">Category</Label>
              <Select value={category} onValueChange={setCategory}>
                <SelectTrigger className="rounded-xl mt-2">
                  <SelectValue placeholder="Select category" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="tops">Tops</SelectItem>
                  <SelectItem value="dresses">Dresses</SelectItem>
                  <SelectItem value="bottoms">Bottoms</SelectItem>
                  <SelectItem value="outerwear">Outerwear</SelectItem>
                  <SelectItem value="accessories">Accessories</SelectItem>
                  <SelectItem value="shoes">Shoes</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div>
              <Label htmlFor="color">Primary Color</Label>
              <Select value={color} onValueChange={setColor}>
                <SelectTrigger className="rounded-xl mt-2">
                  <SelectValue placeholder="Select color" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="black">Black</SelectItem>
                  <SelectItem value="white">White</SelectItem>
                  <SelectItem value="gray">Gray</SelectItem>
                  <SelectItem value="brown">Brown</SelectItem>
                  <SelectItem value="beige">Beige</SelectItem>
                  <SelectItem value="blue">Blue</SelectItem>
                  <SelectItem value="red">Red</SelectItem>
                  <SelectItem value="pink">Pink</SelectItem>
                  <SelectItem value="green">Green</SelectItem>
                  <SelectItem value="yellow">Yellow</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {/* Action Buttons */}
          <div className="flex gap-3 pt-4">
            <Button
              variant="outline"
              onClick={() => onOpenChange(false)}
              className="flex-1 rounded-full"
            >
              Cancel
            </Button>
            <Button
              onClick={handleSubmit}
              className="flex-1 rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3]"
            >
              Add Item
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}