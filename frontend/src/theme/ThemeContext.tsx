import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { colors } from "./colors";
import { DEFAULT_THEME, loadTheme, nextTheme, saveTheme, type Theme } from "./themePreference";

interface ThemeContextType {
  theme: Theme;
  colorScheme: Theme;
  colors: typeof colors.light | typeof colors.dark;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
}

const ThemeContext = createContext<ThemeContextType | undefined>(undefined);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  // First launch is always light. A stored explicit choice replaces it once
  // AsyncStorage hydrates; the device's appearance setting is intentionally not
  // consulted.
  const [theme, setThemeState] = useState<Theme>(DEFAULT_THEME);
  const themeRef = useRef<Theme>(DEFAULT_THEME);
  const userChangedThemeRef = useRef(false);
  const persistenceRef = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => {
    let cancelled = false;
    void loadTheme(AsyncStorage)
      .then((storedTheme) => {
        // A user can reach Settings before this read settles. Their tap is newer
        // than the stored value and must win.
        if (cancelled || userChangedThemeRef.current) return;
        themeRef.current = storedTheme;
        setThemeState(storedTheme);
      })
      .catch((error) => console.warn("Unable to load theme preference", error));
    return () => {
      cancelled = true;
    };
  }, []);

  const setTheme = useCallback((next: Theme) => {
    userChangedThemeRef.current = true;
    themeRef.current = next;
    setThemeState(next);

    // Serialize writes so rapid toggles cannot finish out of order and leave an
    // older choice persisted for the next launch.
    persistenceRef.current = persistenceRef.current
      .catch(() => {})
      .then(() => saveTheme(AsyncStorage, next))
      .catch((error) => console.warn("Unable to save theme preference", error));
  }, []);

  const toggleTheme = useCallback(() => {
    setTheme(nextTheme(themeRef.current));
  }, [setTheme]);

  const themeColors = theme === "dark" ? colors.dark : colors.light;

  const value: ThemeContextType = {
    theme,
    colorScheme: theme,
    colors: themeColors,
    setTheme,
    toggleTheme,
  };

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const context = useContext(ThemeContext);
  if (context === undefined) {
    throw new Error("useTheme must be used within a ThemeProvider");
  }
  return context;
}
