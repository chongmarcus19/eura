import { Camera, Archive, Sparkles, User } from "lucide-react";
import { Sheet, SheetContent } from "./ui/sheet";
import { MiraOrb } from "./MiraOrb";

interface SidebarProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  activeView: string;
  onNavigate: (view: string) => void;
}

export function Sidebar({ open, onOpenChange, activeView, onNavigate }: SidebarProps) {
  const menuItems = [
    {
      id: "live",
      label: "Mira Live",
      description: "Real-time styling",
      icon: Camera,
    },
    {
      id: "closet",
      label: "Closet",
      description: "Browse & manage wardrobe",
      icon: Archive,
    },
    {
      id: "outfit-lab",
      label: "Outfit Lab",
      description: "Create or generate outfits",
      icon: Sparkles,
    },
    {
      id: "profile",
      label: "You",
      description: "Settings, preferences, stats",
      icon: User,
    },
  ];

  const handleNavigate = (view: string) => {
    onNavigate(view);
    onOpenChange(false);
  };

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="left" className="w-80 p-0">
        <div className="flex flex-col h-full bg-background dark:bg-background">
          {/* Header */}
          <div className="p-8 border-b border-border">
            <div className="flex items-center gap-3">
              <div className="scale-75">
                <MiraOrb size="sm" state="idle" />
              </div>
              <h2 className="text-foreground">Mira</h2>
            </div>
          </div>

          {/* Menu Items */}
          <div className="flex-1 p-6 space-y-3">
            {menuItems.map((item) => {
              const Icon = item.icon;
              const isActive = activeView === item.id;
              
              return (
                <button
                  key={item.id}
                  onClick={() => handleNavigate(item.id)}
                  className={`w-full p-5 rounded-2xl transition-all shadow-sm ${
                    isActive
                      ? "bg-accent/20 border border-accent"
                      : "bg-card hover:bg-muted/50 border border-transparent"
                  }`}
                >
                  <div className="flex items-center gap-4">
                    <div
                      className={`p-2.5 rounded-xl transition-colors ${
                        isActive
                          ? "bg-accent text-accent-foreground"
                          : "bg-muted text-muted-foreground"
                      }`}
                    >
                      <Icon className="h-5 w-5" />
                    </div>
                    <div className="flex-1 text-left">
                      <div className={`${isActive ? "text-foreground" : "text-foreground/80"} mb-0.5`}>
                        {item.label}
                      </div>
                      <div className="text-muted-foreground text-sm">
                        {item.description}
                      </div>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
