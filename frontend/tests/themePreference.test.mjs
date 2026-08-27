import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_THEME,
  THEME_STORAGE_KEY,
  loadTheme,
  nextTheme,
  saveTheme,
} from "../src/theme/themePreference.ts";

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem: async (key) => values.get(key) ?? null,
    setItem: async (key, value) => {
      values.set(key, value);
    },
  };
}

test("a device without a saved choice defaults to light", async () => {
  assert.equal(DEFAULT_THEME, "light");
  assert.equal(await loadTheme(memoryStorage()), "light");
});

test("an explicit dark choice persists across a new load", async () => {
  const storage = memoryStorage();
  await saveTheme(storage, "dark");
  assert.equal(await loadTheme(storage), "dark");
});

test("switching back to light replaces the persisted dark choice", async () => {
  const storage = memoryStorage({ [THEME_STORAGE_KEY]: "dark" });
  await saveTheme(storage, "light");
  assert.equal(await loadTheme(storage), "light");
});

test("invalid legacy values fall back to light and toggling is deterministic", async () => {
  assert.equal(await loadTheme(memoryStorage({ [THEME_STORAGE_KEY]: "system" })), "light");
  assert.equal(nextTheme("light"), "dark");
  assert.equal(nextTheme("dark"), "light");
});
