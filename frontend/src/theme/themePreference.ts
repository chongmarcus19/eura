export type Theme = "light" | "dark";

export const DEFAULT_THEME: Theme = "light";
export const THEME_STORAGE_KEY = "eura_theme_preference";

interface ThemeStorage {
  getItem(key: string): Promise<string | null>;
  setItem(key: string, value: string): Promise<unknown>;
}

export function parseStoredTheme(value: string | null): Theme {
  return value === "dark" || value === "light" ? value : DEFAULT_THEME;
}

export function nextTheme(theme: Theme): Theme {
  return theme === "dark" ? "light" : "dark";
}

export async function loadTheme(storage: ThemeStorage): Promise<Theme> {
  return parseStoredTheme(await storage.getItem(THEME_STORAGE_KEY));
}

export async function saveTheme(storage: ThemeStorage, theme: Theme): Promise<void> {
  await storage.setItem(THEME_STORAGE_KEY, theme);
}
