import { useState } from "react";
import { motion, AnimatePresence } from "motion/react";
import { ChevronRight, ChevronLeft, Sparkles } from "lucide-react";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Slider } from "./ui/slider";
import { MiraOrb } from "./MiraOrb";

interface OnboardingProps {
  onComplete: () => void;
}

export function Onboarding({ onComplete }: OnboardingProps) {
  const [currentStep, setCurrentStep] = useState(0);
  const [formData, setFormData] = useState({
    name: "",
    age: "",
    gender: "",
    stylePersonality: [] as string[],
    favoriteColors: [] as string[],
    patterns: [] as string[],
    bodyType: "",
    fitPreference: "",
    occasions: [] as string[],
    budget: "",
    comfortStyle: 50,
    sustainability: "",
    fashionIcons: "",
  });

  const totalSteps = 6;

  const updateFormData = (key: string, value: any) => {
    setFormData((prev) => ({ ...prev, [key]: value }));
  };

  const toggleArrayValue = (key: string, value: string) => {
    setFormData((prev) => ({
      ...prev,
      [key]: prev[key as keyof typeof prev].includes(value)
        ? (prev[key as keyof typeof prev] as string[]).filter((v) => v !== value)
        : [...(prev[key as keyof typeof prev] as string[]), value],
    }));
  };

  const handleNext = () => {
    if (currentStep < totalSteps - 1) {
      setCurrentStep(currentStep + 1);
    } else {
      onComplete();
    }
  };

  const handleBack = () => {
    if (currentStep > 0) {
      setCurrentStep(currentStep - 1);
    }
  };

  const renderStep = () => {
    switch (currentStep) {
      case 0:
        return (
          <div className="flex flex-col items-center justify-center h-full px-6 text-center">
            <motion.div
              initial={{ scale: 0 }}
              animate={{ scale: 1 }}
              transition={{ type: "spring", duration: 0.8 }}
              className="mb-8"
            >
              <MiraOrb size="lg" state="idle" />
            </motion.div>
            <h1 className="mb-3 text-[#0D0D0F]">Welcome to Mira</h1>
            <p className="text-[#1C1C20] mb-2">Your AI fashion stylist</p>
            <p className="text-[#1C1C20]/70 max-w-sm">
              Let's get to know you so I can help you look and feel amazing every day.
            </p>
          </div>
        );

      case 1:
        return (
          <div className="px-6 py-8">
            <h2 className="mb-2 text-[#0D0D0F]">Let's start with the basics</h2>
            <p className="text-[#1C1C20]/70 mb-8">Tell me a bit about yourself</p>
            
            <div className="space-y-6">
              <div>
                <label className="block text-[#0D0D0F] mb-2">What's your name?</label>
                <Input
                  placeholder="Enter your name"
                  value={formData.name}
                  onChange={(e) => updateFormData("name", e.target.value)}
                  className="rounded-2xl"
                />
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-2">Age range</label>
                <div className="grid grid-cols-3 gap-2">
                  {["18-24", "25-34", "35-44", "45-54", "55+"].map((age) => (
                    <button
                      key={age}
                      onClick={() => updateFormData("age", age)}
                      className={`p-3 rounded-xl border-2 transition-all ${
                        formData.age === age
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {age}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-2">Gender</label>
                <div className="grid grid-cols-3 gap-2">
                  {["Woman", "Man", "Non-binary", "Prefer not to say"].map((gender) => (
                    <button
                      key={gender}
                      onClick={() => updateFormData("gender", gender)}
                      className={`p-3 rounded-xl border-2 transition-all ${
                        formData.gender === gender
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {gender}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        );

      case 2:
        const styles = [
          { name: "Minimalist", emoji: "🤍" },
          { name: "Bohemian", emoji: "🌸" },
          { name: "Classic", emoji: "👔" },
          { name: "Edgy", emoji: "🖤" },
          { name: "Romantic", emoji: "💕" },
          { name: "Sporty", emoji: "⚡" },
        ];

        const colors = [
          { name: "Black", color: "bg-black" },
          { name: "White", color: "bg-white border-2 border-gray-300" },
          { name: "Red", color: "bg-red-500" },
          { name: "Blue", color: "bg-blue-500" },
          { name: "Green", color: "bg-green-500" },
          { name: "Pink", color: "bg-pink-500" },
          { name: "Purple", color: "bg-purple-500" },
          { name: "Yellow", color: "bg-yellow-400" },
        ];

        const patterns = ["Solid", "Stripes", "Florals", "Geometric", "Animal Print", "Polka Dots"];

        return (
          <div className="px-6 py-8">
            <h2 className="mb-2 text-[#0D0D0F]">Tell me what styles speak to you</h2>
            <p className="text-[#1C1C20]/70 mb-6">Select all that apply</p>

            <div className="space-y-6">
              <div>
                <label className="block text-[#0D0D0F] mb-3">Style Personality</label>
                <div className="grid grid-cols-2 gap-2">
                  {styles.map((style) => (
                    <button
                      key={style.name}
                      onClick={() => toggleArrayValue("stylePersonality", style.name)}
                      className={`p-4 rounded-xl border-2 transition-all ${
                        formData.stylePersonality.includes(style.name)
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      <div className="text-2xl mb-1">{style.emoji}</div>
                      <div className="text-[#0D0D0F]">{style.name}</div>
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-3">Favorite Colors</label>
                <div className="grid grid-cols-4 gap-2">
                  {colors.map((color) => (
                    <button
                      key={color.name}
                      onClick={() => toggleArrayValue("favoriteColors", color.name)}
                      className={`h-14 rounded-xl ${color.color} ${
                        formData.favoriteColors.includes(color.name)
                          ? "ring-4 ring-[#A2A7F2] ring-offset-2"
                          : ""
                      }`}
                    />
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-3">Pattern Preferences</label>
                <div className="grid grid-cols-2 gap-2">
                  {patterns.map((pattern) => (
                    <button
                      key={pattern}
                      onClick={() => toggleArrayValue("patterns", pattern)}
                      className={`p-3 rounded-xl border-2 transition-all ${
                        formData.patterns.includes(pattern)
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {pattern}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        );

      case 3:
        const bodyTypes = ["Petite", "Tall", "Curvy", "Athletic", "Plus Size"];
        const fitPreferences = ["Fitted", "Relaxed", "Oversized", "Mix"];
        const occasions = ["Work", "Casual", "Date Night", "Workout", "Formal", "Travel"];

        return (
          <div className="px-6 py-8">
            <h2 className="mb-2 text-[#0D0D0F]">Fit & Lifestyle</h2>
            <p className="text-[#1C1C20]/70 mb-6">Help me understand what works for you</p>

            <div className="space-y-6">
              <div>
                <label className="block text-[#0D0D0F] mb-3">Body Type</label>
                <div className="grid grid-cols-2 gap-2">
                  {bodyTypes.map((type) => (
                    <button
                      key={type}
                      onClick={() => updateFormData("bodyType", type)}
                      className={`p-3 rounded-xl border-2 transition-all ${
                        formData.bodyType === type
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {type}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-3">Fit Preference</label>
                <div className="grid grid-cols-2 gap-2">
                  {fitPreferences.map((fit) => (
                    <button
                      key={fit}
                      onClick={() => updateFormData("fitPreference", fit)}
                      className={`p-3 rounded-xl border-2 transition-all ${
                        formData.fitPreference === fit
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {fit}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-3">Typical Occasions</label>
                <div className="grid grid-cols-2 gap-2">
                  {occasions.map((occasion) => (
                    <button
                      key={occasion}
                      onClick={() => toggleArrayValue("occasions", occasion)}
                      className={`p-3 rounded-xl border-2 transition-all ${
                        formData.occasions.includes(occasion)
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {occasion}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        );

      case 4:
        const budgets = ["Budget-Friendly", "Mid-Range", "Premium", "Luxury", "Mix"];
        const sustainability = ["Very Important", "Somewhat", "Not a Priority"];

        return (
          <div className="px-6 py-8">
            <h2 className="mb-2 text-[#0D0D0F]">Values & Preferences</h2>
            <p className="text-[#1C1C20]/70 mb-6">What matters most to you?</p>

            <div className="space-y-6">
              <div>
                <label className="block text-[#0D0D0F] mb-3">Budget</label>
                <div className="grid grid-cols-2 gap-2">
                  {budgets.map((budget) => (
                    <button
                      key={budget}
                      onClick={() => updateFormData("budget", budget)}
                      className={`p-3 rounded-xl border-2 transition-all ${
                        formData.budget === budget
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {budget}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-3">
                  Comfort vs. Style
                </label>
                <div className="px-2 py-4">
                  <div className="flex justify-between mb-2 text-[#1C1C20]/70">
                    <span>Comfort First</span>
                    <span>Style First</span>
                  </div>
                  <Slider
                    value={[formData.comfortStyle]}
                    onValueChange={(value) => updateFormData("comfortStyle", value[0])}
                    max={100}
                    step={1}
                    className="w-full"
                  />
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-3">Sustainability</label>
                <div className="space-y-2">
                  {sustainability.map((option) => (
                    <button
                      key={option}
                      onClick={() => updateFormData("sustainability", option)}
                      className={`w-full p-3 rounded-xl border-2 transition-all ${
                        formData.sustainability === option
                          ? "border-[#A2A7F2] bg-[#A2A7F2]/10 text-[#0D0D0F]"
                          : "border-[#E6E5E1] hover:border-[#1C1C20]/20"
                      }`}
                    >
                      {option}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-[#0D0D0F] mb-2">
                  Fashion Icons (Optional)
                </label>
                <Input
                  placeholder="e.g., Zendaya, Harry Styles"
                  value={formData.fashionIcons}
                  onChange={(e) => updateFormData("fashionIcons", e.target.value)}
                  className="rounded-2xl"
                />
              </div>
            </div>
          </div>
        );

      case 5:
        return (
          <div className="flex flex-col items-center justify-center h-full px-6 text-center">
            <motion.div
              initial={{ scale: 0 }}
              animate={{ scale: 1 }}
              transition={{ type: "spring", duration: 0.8 }}
              className="mb-8"
            >
              <Sparkles className="h-20 w-20 text-[#A2A7F2]" />
            </motion.div>
            <h2 className="mb-3 text-[#0D0D0F]">Almost there!</h2>
            <p className="text-[#1C1C20]/70 mb-8 max-w-sm">
              To provide personalized styling, Mira needs access to your camera and microphone.
            </p>
            <div className="space-y-3 w-full max-w-sm">
              <div className="p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30 text-left">
                <div className="flex items-start gap-3">
                  <div className="text-2xl">📸</div>
                  <div>
                    <div className="text-[#0D0D0F] mb-1">Camera</div>
                    <div className="text-[#1C1C20]/70">
                      See your outfits in real-time
                    </div>
                  </div>
                </div>
              </div>
              <div className="p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30 text-left">
                <div className="flex items-start gap-3">
                  <div className="text-2xl">🎤</div>
                  <div>
                    <div className="text-[#0D0D0F] mb-1">Microphone</div>
                    <div className="text-[#1C1C20]/70">
                      Talk to Mira hands-free
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        );

      default:
        return null;
    }
  };

  return (
    <div className="fixed inset-0 bg-[#F7F6F3] z-50 flex flex-col">
      {/* Progress Bar */}
      <div className="h-1 bg-[#E6E5E1]">
        <motion.div
          className="h-full bg-[#A2A7F2]"
          initial={{ width: 0 }}
          animate={{ width: `${((currentStep + 1) / totalSteps) * 100}%` }}
          transition={{ duration: 0.3 }}
        />
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto">
        <AnimatePresence mode="wait">
          <motion.div
            key={currentStep}
            initial={{ opacity: 0, x: 20 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -20 }}
            transition={{ duration: 0.3 }}
            className="h-full"
          >
            {renderStep()}
          </motion.div>
        </AnimatePresence>
      </div>

      {/* Navigation */}
      <div className="p-6 border-t border-[#E6E5E1] bg-[#F7F6F3]">
        <div className="flex gap-3">
          {currentStep > 0 && (
            <Button
              variant="outline"
              onClick={handleBack}
              className="rounded-full border-[#E6E5E1]"
              size="lg"
            >
              <ChevronLeft className="h-5 w-5" />
            </Button>
          )}
          <Button
            onClick={handleNext}
            className="flex-1 rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3] h-12 shadow-lg border-none"
            size="lg"
          >
            {currentStep === totalSteps - 1 ? "Enable & Start" : "Next"}
            <ChevronRight className="ml-2 h-5 w-5" />
          </Button>
        </div>
        {/* Skip Button */}
        <div className="mt-3 text-center">
          <button
            onClick={onComplete}
            className="text-[#1C1C20]/60 hover:text-[#0D0D0F] transition-colors"
          >
            Skip for now
          </button>
        </div>
      </div>
    </div>
  );
}
