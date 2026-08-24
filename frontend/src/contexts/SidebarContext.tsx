import { createContext, useContext } from "react";

export interface SidebarContextType {
  sidebarVisible: boolean;
  setSidebarVisible: (visible: boolean) => void;
  activeScreen: string;
  setActiveScreen: (screen: string) => void;
  navigation: { navigate: (screen: string, params?: any) => void };
  martGap: { label: string; examples: string } | null;
  setMartGap: (gap: { label: string; examples: string } | null) => void;
  /**
   * True while onboarding beats are running (LiveScreen's areBeatsActive).
   * Consumed by the tab bar (board first-session-coaching #1 issue 4) so the
   * user can't navigate away mid-onboarding — beats own the whole screen.
   */
  beatsActive: boolean;
  setBeatsActive: (active: boolean) => void;
}

export const SidebarContext = createContext<SidebarContextType>({
  sidebarVisible: false,
  setSidebarVisible: () => {},
  activeScreen: "Live",
  setActiveScreen: () => {},
  navigation: { navigate: () => {} },
  martGap: null,
  setMartGap: () => {},
  beatsActive: false,
  setBeatsActive: () => {},
});

export const useSidebar = () => useContext(SidebarContext);
