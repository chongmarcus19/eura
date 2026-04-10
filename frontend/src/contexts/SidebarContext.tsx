import { createContext, useContext } from "react";

export interface SidebarContextType {
  sidebarVisible: boolean;
  setSidebarVisible: (visible: boolean) => void;
  activeScreen: string;
  setActiveScreen: (screen: string) => void;
  navigation: { navigate: (screen: string, params?: any) => void };
  martGap: { label: string; examples: string } | null;
  setMartGap: (gap: { label: string; examples: string } | null) => void;
}

export const SidebarContext = createContext<SidebarContextType>({
  sidebarVisible: false,
  setSidebarVisible: () => {},
  activeScreen: "Live",
  setActiveScreen: () => {},
  navigation: { navigate: () => {} },
  martGap: null,
  setMartGap: () => {},
});

export const useSidebar = () => useContext(SidebarContext);
