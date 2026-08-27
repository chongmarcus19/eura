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
   * True while the full-screen onboarding beats are running. Consumed by the
   * tab bar so the user can't navigate away while that authored experience owns
   * the conversation. The first live session uses normal app navigation.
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
