import { Menu, ChevronRight, Heart, Archive, Sparkles, Mic } from "lucide-react";
import { Button } from "./ui/button";
import { Switch } from "./ui/switch";
import { Avatar, AvatarFallback } from "./ui/avatar";
import { toast } from "sonner@2.0.3";

interface ProfileProps {
  onMenuClick: () => void;
  voiceActivationEnabled: boolean;
  onVoiceActivationToggle: (enabled: boolean) => void;
  darkMode: boolean;
  onDarkModeToggle: (enabled: boolean) => void;
}

export function Profile({ onMenuClick, voiceActivationEnabled, onVoiceActivationToggle, darkMode, onDarkModeToggle }: ProfileProps) {
  const handleVoiceToggle = (enabled: boolean) => {
    onVoiceActivationToggle(enabled);
    if (enabled) {
      toast.success('Voice activation enabled. Say "Hey Eura" to activate!');
    } else {
      toast.info("Voice activation disabled");
    }
  };

  const handleDarkModeToggle = (enabled: boolean) => {
    onDarkModeToggle(enabled);
    if (enabled) {
      toast.success("Dark mode enabled");
    } else {
      toast.success("Light mode enabled");
    }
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
          <h1 className="text-foreground">Profile</h1>
          <div className="w-10" /> {/* Spacer */}
        </div>
      </div>

      {/* Profile Header */}
      <div className="relative">
        <div className="h-32 bg-[#A2A7F2]" />
        <div className="absolute -bottom-12 left-0 right-0 flex justify-center">
          <Avatar className="h-24 w-24 border-4 border-background shadow-lg">
            <AvatarFallback className="bg-[#A2A7F2] text-[#F7F6F3] text-2xl">
              M
            </AvatarFallback>
          </Avatar>
        </div>
      </div>

      <div className="mt-16 px-6">
        <h2 className="text-center text-foreground mb-1">Eura User</h2>
        <p className="text-center text-muted-foreground mb-6">Fashion Enthusiast</p>

        {/* Stats */}
        <div className="grid grid-cols-2 gap-4 mb-8">
          <div className="text-center p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/20">
            <div className="text-2xl mb-1 text-foreground">24</div>
            <div className="text-muted-foreground flex items-center justify-center gap-1">
              <Sparkles className="h-4 w-4" />
              Outfits
            </div>
          </div>
          <div className="text-center p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/20">
            <div className="text-2xl mb-1 text-foreground">48</div>
            <div className="text-muted-foreground flex items-center justify-center gap-1">
              <Archive className="h-4 w-4" />
              Items
            </div>
          </div>
        </div>

        {/* Style Summary */}
        <div className="mb-8 p-5 rounded-2xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
          <h3 className="text-foreground mb-2">Style Summary</h3>
          <p className="text-muted-foreground">
            Eura's learning your vibe — You love minimalist and classic styles with a preference for neutral colors and clean lines.
          </p>
        </div>

        {/* Settings Sections */}
        <div className="space-y-6 pb-8">
          {/* App Settings */}
          <div>
            <h3 className="text-foreground mb-3">App Settings</h3>
            <div className="space-y-2">
              <div className="flex items-center justify-between p-4 rounded-xl bg-muted/50">
                <span className="text-foreground">Dark Mode</span>
                <Switch 
                  checked={darkMode}
                  onCheckedChange={handleDarkModeToggle}
                />
              </div>
              <div className="flex items-center justify-between p-4 rounded-xl bg-muted/50">
                <span className="text-foreground">Notifications</span>
                <Switch defaultChecked />
              </div>
            </div>
          </div>

          {/* AI Features */}
          <div>
            <h3 className="text-foreground mb-3">AI Features</h3>
            <div className="space-y-2">
              <div className="flex items-center justify-between p-4 rounded-xl bg-[#A2A7F2]/10 border border-[#A2A7F2]/30">
                <div className="flex items-center gap-3">
                  <Mic className="h-5 w-5 text-[#A2A7F2]" />
                  <div>
                    <div className="text-foreground">Voice Activation</div>
                    <div className="text-muted-foreground">Say "Hey Eura" to activate</div>
                  </div>
                </div>
                <Switch 
                  checked={voiceActivationEnabled}
                  onCheckedChange={handleVoiceToggle}
                />
              </div>
              <button className="w-full flex items-center justify-between p-4 rounded-xl bg-muted/50 hover:bg-muted transition-all">
                <span className="text-foreground">Manage Preferences</span>
                <ChevronRight className="h-5 w-5 text-muted-foreground" />
              </button>
            </div>
          </div>

          {/* Privacy */}
          <div>
            <h3 className="text-foreground mb-3">Privacy</h3>
            <div className="space-y-2">
              <button className="w-full flex items-center justify-between p-4 rounded-xl bg-muted/50 hover:bg-muted transition-all">
                <span className="text-foreground">Manage Data</span>
                <ChevronRight className="h-5 w-5 text-muted-foreground" />
              </button>
              <button className="w-full flex items-center justify-between p-4 rounded-xl bg-muted/50 hover:bg-muted transition-all">
                <span className="text-foreground">Camera & Microphone</span>
                <ChevronRight className="h-5 w-5 text-muted-foreground" />
              </button>
            </div>
          </div>

          {/* Edit Profile */}
          <Button className="w-full rounded-full bg-[#A2A7F2] hover:bg-[#8A90E5] text-[#F7F6F3] h-12 shadow-lg">
            Edit Profile
          </Button>
        </div>
      </div>
    </div>
  );
}
