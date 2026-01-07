/**
 * =============================================================================
 * ADD ITEM DIALOG - INTEGRATED WITH API
 * =============================================================================
 * 
 * Dialog for adding new clothing items to the user's closet.
 * Supports camera capture and gallery upload with AI-powered image analysis.
 * 
 * API Endpoints Used:
 * - POST /api/images/upload - Upload and process image
 * - POST /api/images/analyze - AI analyze clothing image
 * - POST /api/closet/items - Create new item
 * 
 * =============================================================================
 */

import { useState, useRef, useCallback } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "./ui/dialog";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./ui/select";
import { Camera, Upload, Loader2, X, Sparkles } from "lucide-react";
import { toast } from "sonner";

// API imports
import { useAddClosetItem, useImageUpload, useImageAnalysis } from "../services/hooks/useApi";
import type { 
  ClothingCategory, 
  Color, 
  Pattern,
  Occasion,
  Season,
  CreateClothingItemRequest 
} from "../types/api.types";

interface AddItemDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onItemAdded: () => void;
}

/**
 * Dialog for adding new clothing items
 * 
 * Flow:
 * 1. User captures/uploads image
 * 2. Image is uploaded and processed (background removal)
 * 3. AI analyzes image to suggest attributes
 * 4. User confirms/edits attributes
 * 5. Item is saved to closet
 */
export function AddItemDialog({ open, onOpenChange, onItemAdded }: AddItemDialogProps) {
  // ==========================================================================
  // STATE
  // ==========================================================================
  
  const [step, setStep] = useState<'upload' | 'details'>('upload');
  const [selectedImage, setSelectedImage] = useState<File | null>(null);
  const [imagePreview, setImagePreview] = useState<string | null>(null);
  const [processedImageUrl, setProcessedImageUrl] = useState<string | null>(null);
  
  // Form fields
  const [itemName, setItemName] = useState("");
  const [category, setCategory] = useState<ClothingCategory | "">("");
  const [primaryColor, setPrimaryColor] = useState<Color | "">("");
  const [pattern, setPattern] = useState<Pattern | "">("");
  const [brand, setBrand] = useState("");
  const [size, setSize] = useState("");
  const [occasions, setOccasions] = useState<Occasion[]>([]);
  const [seasons, setSeasons] = useState<Season[]>([]);
  
  // AI suggestions
  const [aiSuggestions, setAiSuggestions] = useState<{
    category?: ClothingCategory;
    color?: Color;
    pattern?: Pattern;
    confidence?: number;
  } | null>(null);
  
  const fileInputRef = useRef<HTMLInputElement>(null);
  
  // ==========================================================================
  // API HOOKS
  // ==========================================================================
  
  const imageUpload = useImageUpload();
  const imageAnalysis = useImageAnalysis();
  const addItem = useAddClosetItem();
  
  // ==========================================================================
  // HANDLERS
  // ==========================================================================
  
  /**
   * Handle file selection from gallery
   */
  const handleFileSelect = useCallback(async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    
    // Validate file type
    if (!file.type.startsWith('image/')) {
      toast.error("Please select an image file");
      return;
    }
    
    // Validate file size (max 10MB)
    if (file.size > 10 * 1024 * 1024) {
      toast.error("Image must be less than 10MB");
      return;
    }
    
    setSelectedImage(file);
    
    // Create preview
    const reader = new FileReader();
    reader.onload = (e) => {
      setImagePreview(e.target?.result as string);
    };
    reader.readAsDataURL(file);
    
    // Upload and analyze image
    await processImage(file);
  }, []);
  
  /**
   * Handle camera capture (mobile)
   */
  const handleCameraCapture = useCallback(() => {
    // Create hidden input for camera
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/*';
    input.capture = 'environment'; // Use back camera
    input.onchange = (e) => {
      const file = (e.target as HTMLInputElement).files?.[0];
      if (file) {
        handleFileSelect({ target: { files: [file] } } as unknown as React.ChangeEvent<HTMLInputElement>);
      }
    };
    input.click();
  }, [handleFileSelect]);
  
  /**
   * Upload and analyze the selected image
   * 
   * API Calls:
   * 1. POST /api/images/upload - Upload and process image
   * 2. POST /api/images/analyze - Get AI suggestions
   */
  const processImage = useCallback(async (file: File) => {
    try {
      // Upload image
      const uploadResult = await imageUpload.mutate({
        file,
        type: 'clothing',
        removeBackground: true,
      });
      
      setProcessedImageUrl(uploadResult.imageUrl);
      
      // If upload included analysis, use it
      if (uploadResult.analysis) {
        setAiSuggestions({
          category: uploadResult.analysis.category,
          color: uploadResult.analysis.color,
          pattern: uploadResult.analysis.pattern,
          confidence: uploadResult.analysis.confidence,
        });
        
        // Pre-fill form with AI suggestions
        if (uploadResult.analysis.category) {
          setCategory(uploadResult.analysis.category);
        }
        if (uploadResult.analysis.color) {
          setPrimaryColor(uploadResult.analysis.color);
        }
        if (uploadResult.analysis.pattern) {
          setPattern(uploadResult.analysis.pattern);
        }
        
        toast.success("AI analyzed your item!", {
          description: "Review the suggested details below",
        });
      }
      
      setStep('details');
    } catch (error) {
      toast.error("Failed to process image", {
        description: "Please try again",
      });
    }
  }, [imageUpload]);
  
  /**
   * Request AI analysis for current image
   */
  const requestAiAnalysis = useCallback(async () => {
    if (!processedImageUrl) return;
    
    try {
      const analysis = await imageAnalysis.mutate(processedImageUrl);
      
      setAiSuggestions({
        category: analysis.category,
        color: analysis.color,
        pattern: analysis.pattern,
        confidence: analysis.confidence,
      });
      
      toast.success("AI analysis complete!");
    } catch (error) {
      toast.error("Failed to analyze image");
    }
  }, [processedImageUrl, imageAnalysis]);
  
  /**
   * Submit the new item
   * 
   * API: POST /api/closet/items
   */
  const handleSubmit = useCallback(async () => {
    // Validation
    if (!itemName.trim()) {
      toast.error("Please enter an item name");
      return;
    }
    if (!category) {
      toast.error("Please select a category");
      return;
    }
    if (!primaryColor) {
      toast.error("Please select a color");
      return;
    }
    if (!selectedImage && !processedImageUrl) {
      toast.error("Please upload an image");
      return;
    }
    
    try {
      const itemData: CreateClothingItemRequest = {
        name: itemName.trim(),
        category: category as ClothingCategory,
        primaryColor: primaryColor as Color,
        pattern: pattern as Pattern || undefined,
        image: selectedImage || processedImageUrl!,
        brand: brand.trim() || undefined,
        size: size.trim() || undefined,
        occasions: occasions.length > 0 ? occasions : undefined,
        seasons: seasons.length > 0 ? seasons : undefined,
      };
      
      await addItem.mutate(itemData);
      
      toast.success("Item added to your closet!");
      onItemAdded();
      handleClose();
    } catch (error) {
      toast.error("Failed to add item", {
        description: "Please try again",
      });
    }
  }, [
    itemName, category, primaryColor, pattern, selectedImage, 
    processedImageUrl, brand, size, occasions, seasons,
    addItem, onItemAdded
  ]);
  
  /**
   * Reset dialog state and close
   */
  const handleClose = useCallback(() => {
    setStep('upload');
    setSelectedImage(null);
    setImagePreview(null);
    setProcessedImageUrl(null);
    setItemName("");
    setCategory("");
    setPrimaryColor("");
    setPattern("");
    setBrand("");
    setSize("");
    setOccasions([]);
    setSeasons([]);
    setAiSuggestions(null);
    onOpenChange(false);
  }, [onOpenChange]);
  
  /**
   * Toggle selection in a multi-select array
   */
  const toggleArrayValue = useCallback(<T extends string>(
    value: T,
    array: T[],
    setter: React.Dispatch<React.SetStateAction<T[]>>
  ) => {
    if (array.includes(value)) {
      setter(array.filter(v => v !== value));
    } else {
      setter([...array, value]);
    }
  }, []);
  
  // ==========================================================================
  // RENDER
  // ==========================================================================
  
  const isProcessing = imageUpload.isLoading || imageAnalysis.isLoading;
  const isSubmitting = addItem.isLoading;
  
  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-md max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {step === 'upload' ? 'Add Item to Closet' : 'Item Details'}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-6 py-4">
          {/* Step 1: Image Upload */}
          {step === 'upload' && (
            <>
              {/* Image Upload Area */}
              <div className="space-y-3">
                <Label>Item Photo</Label>
                
                {!imagePreview ? (
                  <div className="border-2 border-dashed border-border rounded-2xl p-8 text-center hover:border-[#A2A7F2] transition-colors">
                    <div className="flex flex-col items-center gap-3">
                      <div className="p-4 rounded-full bg-[#A2A7F2]/10">
                        <Upload className="h-6 w-6 text-[#A2A7F2]" />
                      </div>
                      <div>
                        <p className="text-foreground mb-1">Upload or take a photo</p>
                        <p className="text-muted-foreground text-sm">Tap to choose</p>
                      </div>
                      <div className="flex gap-2 mt-2">
                        <Button 
                          variant="outline" 
                          size="sm" 
                          className="rounded-full"
                          onClick={handleCameraCapture}
                          disabled={isProcessing}
                        >
                          <Camera className="h-4 w-4 mr-2" />
                          Camera
                        </Button>
                        <Button 
                          variant="outline" 
                          size="sm" 
                          className="rounded-full"
                          onClick={() => fileInputRef.current?.click()}
                          disabled={isProcessing}
                        >
                          <Upload className="h-4 w-4 mr-2" />
                          Gallery
                        </Button>
                      </div>
                    </div>
                    
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept="image/*"
                      className="hidden"
                      onChange={handleFileSelect}
                    />
                  </div>
                ) : (
                  <div className="relative rounded-2xl overflow-hidden bg-gray-100">
                    <img 
                      src={imagePreview} 
                      alt="Preview" 
                      className="w-full aspect-square object-cover"
                    />
                    
                    {isProcessing && (
                      <div className="absolute inset-0 bg-black/50 flex items-center justify-center">
                        <div className="text-center text-white">
                          <Loader2 className="h-8 w-8 animate-spin mx-auto mb-2" />
                          <p className="text-sm">Processing image...</p>
                        </div>
                      </div>
                    )}
                    
                    {!isProcessing && (
                      <button
                        onClick={() => {
                          setSelectedImage(null);
                          setImagePreview(null);
                        }}
                        className="absolute top-2 right-2 p-2 rounded-full bg-black/50 hover:bg-black/70 transition-colors"
                      >
                        <X className="h-4 w-4 text-white" />
                      </button>
                    )}
                  </div>
                )}
              </div>
            </>
          )}
          
          {/* Step 2: Item Details */}
          {step === 'details' && (
            <>
              {/* AI Suggestions Banner */}
              {aiSuggestions && aiSuggestions.confidence && aiSuggestions.confidence > 0.7 && (
                <div className="p-4 rounded-xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
                  <div className="flex items-center gap-2 mb-2">
                    <Sparkles className="h-4 w-4 text-[#A2A7F2]" />
                    <span className="text-sm font-medium text-[#A2A7F2]">AI Suggestions Applied</span>
                  </div>
                  <p className="text-sm text-muted-foreground">
                    Mira detected this as a {aiSuggestions.color?.toLowerCase()} {aiSuggestions.category}. 
                    Feel free to adjust if needed.
                  </p>
                </div>
              )}
              
              {/* Image Preview (smaller) */}
              {processedImageUrl && (
                <div className="flex gap-4 items-start">
                  <div className="w-24 h-32 rounded-xl overflow-hidden bg-gray-100 flex-shrink-0">
                    <img 
                      src={processedImageUrl} 
                      alt="Item" 
                      className="w-full h-full object-cover"
                    />
                  </div>
                  <Button 
                    variant="outline" 
                    size="sm"
                    onClick={requestAiAnalysis}
                    disabled={imageAnalysis.isLoading}
                  >
                    {imageAnalysis.isLoading ? (
                      <Loader2 className="h-4 w-4 animate-spin mr-2" />
                    ) : (
                      <Sparkles className="h-4 w-4 mr-2" />
                    )}
                    Re-analyze
                  </Button>
                </div>
              )}
              
              {/* Form Fields */}
              <div className="space-y-4">
                <div>
                  <Label htmlFor="item-name">Item Name *</Label>
                  <Input
                    id="item-name"
                    placeholder="e.g., Black Leather Jacket"
                    value={itemName}
                    onChange={(e) => setItemName(e.target.value)}
                    className="rounded-xl mt-2"
                  />
                </div>

                <div>
                  <Label htmlFor="category">Category *</Label>
                  <Select value={category} onValueChange={(v) => setCategory(v as ClothingCategory)}>
                    <SelectTrigger className="rounded-xl mt-2">
                      <SelectValue placeholder="Select category" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="tops">Tops</SelectItem>
                      <SelectItem value="dresses">Dresses</SelectItem>
                      <SelectItem value="bottoms">Bottoms</SelectItem>
                      <SelectItem value="outerwear">Outerwear</SelectItem>
                      <SelectItem value="shoes">Shoes</SelectItem>
                      <SelectItem value="accessories">Accessories</SelectItem>
                      <SelectItem value="bags">Bags</SelectItem>
                      <SelectItem value="jewelry">Jewelry</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <Label htmlFor="color">Primary Color *</Label>
                  <Select value={primaryColor} onValueChange={(v) => setPrimaryColor(v as Color)}>
                    <SelectTrigger className="rounded-xl mt-2">
                      <SelectValue placeholder="Select color" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="Black">Black</SelectItem>
                      <SelectItem value="White">White</SelectItem>
                      <SelectItem value="Gray">Gray</SelectItem>
                      <SelectItem value="Navy">Navy</SelectItem>
                      <SelectItem value="Brown">Brown</SelectItem>
                      <SelectItem value="Beige">Beige</SelectItem>
                      <SelectItem value="Cream">Cream</SelectItem>
                      <SelectItem value="Blue">Blue</SelectItem>
                      <SelectItem value="Red">Red</SelectItem>
                      <SelectItem value="Pink">Pink</SelectItem>
                      <SelectItem value="Green">Green</SelectItem>
                      <SelectItem value="Yellow">Yellow</SelectItem>
                      <SelectItem value="Purple">Purple</SelectItem>
                      <SelectItem value="Orange">Orange</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <Label htmlFor="pattern">Pattern</Label>
                  <Select value={pattern} onValueChange={(v) => setPattern(v as Pattern)}>
                    <SelectTrigger className="rounded-xl mt-2">
                      <SelectValue placeholder="Select pattern (optional)" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="Solid">Solid</SelectItem>
                      <SelectItem value="Stripes">Stripes</SelectItem>
                      <SelectItem value="Florals">Florals</SelectItem>
                      <SelectItem value="Geometric">Geometric</SelectItem>
                      <SelectItem value="Animal Print">Animal Print</SelectItem>
                      <SelectItem value="Polka Dots">Polka Dots</SelectItem>
                      <SelectItem value="Plaid">Plaid</SelectItem>
                      <SelectItem value="Abstract">Abstract</SelectItem>
                    </SelectContent>
                  </Select>
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <Label htmlFor="brand">Brand</Label>
                    <Input
                      id="brand"
                      placeholder="e.g., Zara"
                      value={brand}
                      onChange={(e) => setBrand(e.target.value)}
                      className="rounded-xl mt-2"
                    />
                  </div>
                  <div>
                    <Label htmlFor="size">Size</Label>
                    <Input
                      id="size"
                      placeholder="e.g., M"
                      value={size}
                      onChange={(e) => setSize(e.target.value)}
                      className="rounded-xl mt-2"
                    />
                  </div>
                </div>
                
                {/* Occasions */}
                <div>
                  <Label>Best for (optional)</Label>
                  <div className="flex flex-wrap gap-2 mt-2">
                    {(['Work', 'Casual', 'Date Night', 'Formal', 'Travel', 'Workout'] as Occasion[]).map((occ) => (
                      <button
                        key={occ}
                        type="button"
                        onClick={() => toggleArrayValue(occ, occasions, setOccasions)}
                        className={`px-3 py-1.5 rounded-full text-sm transition-colors ${
                          occasions.includes(occ)
                            ? "bg-[#A2A7F2] text-white"
                            : "bg-gray-100 text-gray-700 hover:bg-gray-200"
                        }`}
                      >
                        {occ}
                      </button>
                    ))}
                  </div>
                </div>
                
                {/* Seasons */}
                <div>
                  <Label>Seasons (optional)</Label>
                  <div className="flex flex-wrap gap-2 mt-2">
                    {(['Spring', 'Summer', 'Fall', 'Winter'] as Season[]).map((season) => (
                      <button
                        key={season}
                        type="button"
                        onClick={() => toggleArrayValue(season, seasons, setSeasons)}
                        className={`px-3 py-1.5 rounded-full text-sm transition-colors ${
                          seasons.includes(season)
                            ? "bg-[#A2A7F2] text-white"
                            : "bg-gray-100 text-gray-700 hover:bg-gray-200"
                        }`}
                      >
                        {season}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </>
          )}

          {/* Action Buttons */}
          <div className="flex gap-3 pt-4">
            {step === 'details' && (
              <Button
                variant="outline"
                onClick={() => setStep('upload')}
                className="flex-1 rounded-full"
                disabled={isSubmitting}
              >
                Back
              </Button>
            )}
            <Button
              variant="outline"
              onClick={handleClose}
              className="flex-1 rounded-full"
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            {step === 'details' && (
              <Button
                onClick={handleSubmit}
                className="flex-1 rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3]"
                disabled={isSubmitting || !itemName || !category || !primaryColor}
              >
                {isSubmitting ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin mr-2" />
                    Adding...
                  </>
                ) : (
                  "Add Item"
                )}
              </Button>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
