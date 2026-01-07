import { useState, useEffect } from "react";
import { MiraLive } from "./components/MiraLive";
import { Onboarding } from "./components/Onboarding";
import { Closet } from "./components/Closet";
import { OutfitLab } from "./components/OutfitLab";
import { Profile } from "./components/Profile";
import { Sidebar } from "./components/Sidebar";
import { Toaster } from "./components/ui/sonner";

type AppView = "onboarding" | "live" | "closet" | "outfit-lab" | "profile";

export default function App() {
  const [currentView, setCurrentView] = useState<AppView>("onboarding");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [voiceActivationEnabled, setVoiceActivationEnabled] = useState(true);
  const [hasSeenGreeting, setHasSeenGreeting] = useState(false);
  const [darkMode, setDarkMode] = useState(false);

  // Apply dark mode class to document
  useEffect(() => {
    if (darkMode) {
      document.documentElement.classList.add('dark');
    } else {
      document.documentElement.classList.remove('dark');
    }
  }, [darkMode]);

  const handleOnboardingComplete = () => {
    setCurrentView("live");
  };

  const handleNavigate = (view: string) => {
    setCurrentView(view as AppView);
    setSidebarOpen(false);
  };

  const handleDismissGreeting = () => {
    setHasSeenGreeting(true);
  };

  return (
    <>
      <div className={`relative ${darkMode ? 'dark' : ''}`}>
        {currentView === "onboarding" && (
          <Onboarding onComplete={handleOnboardingComplete} />
        )}

        {currentView === "live" && (
          <MiraLive 
            onMenuClick={() => setSidebarOpen(true)} 
            voiceActivationEnabled={voiceActivationEnabled}
            showGreeting={!hasSeenGreeting}
            onDismissGreeting={handleDismissGreeting}
          />
        )}

        {currentView === "closet" && (
          <Closet onMenuClick={() => setSidebarOpen(true)} />
        )}

        {currentView === "outfit-lab" && (
          <OutfitLab onMenuClick={() => setSidebarOpen(true)} />
        )}

        {currentView === "profile" && (
          <Profile 
            onMenuClick={() => setSidebarOpen(true)}
            voiceActivationEnabled={voiceActivationEnabled}
            onVoiceActivationToggle={setVoiceActivationEnabled}
            darkMode={darkMode}
            onDarkModeToggle={setDarkMode}
          />
        )}

        {/* Sidebar - shared across all views */}
        <Sidebar
          open={sidebarOpen}
          onOpenChange={setSidebarOpen}
          activeView={currentView}
          onNavigate={handleNavigate}
        />
      </div>
      <Toaster position="top-center" />
    </>
  );
}
