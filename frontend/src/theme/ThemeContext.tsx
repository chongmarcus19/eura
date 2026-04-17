import React, { createContext, useContext, useState, useEffect } from "react";
import { useColorScheme } from "react-native";
import { colors } from "./colors";

type Theme = "light" | "dark" | "system";
type ColorScheme = "light" | "dark";

interface ThemeContextType {
  theme: Theme;
  colorScheme: ColorScheme;
  colors: typeof colors.light | typeof colors.dark;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
}

const ThemeContext = createContext<ThemeContextType | undefined>(undefined);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const rawScheme = useColorScheme();
  const systemColorScheme: ColorScheme = rawScheme === "dark" ? "dark" : "light";
  const [theme, setTheme] = useState<Theme>("system");

  const colorScheme: ColorScheme = theme === "system" ? systemColorScheme : theme;
  const themeColors = colorScheme === "dark" ? colors.dark : colors.light;

  const toggleTheme = () => {
    setTheme((prev) => {
      if (prev === "light" || prev === "system") return "dark";
      return "light";
    });
  };

  const value: ThemeContextType = {
    theme,
    colorScheme,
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
