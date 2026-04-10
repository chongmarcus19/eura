/**
 * Secure token storage using expo-secure-store (iOS Keychain).
 *
 * Tokens (access + refresh) are stored encrypted via the OS keychain.
 * Non-sensitive data (user profile cache, onboarding flags) stays in AsyncStorage.
 */

import * as SecureStore from "expo-secure-store";
import { STORAGE_KEYS } from "./config";

/**
 * Read a token from the secure keychain.
 */
export async function getSecureItem(key: string): Promise<string | null> {
  try {
    return await SecureStore.getItemAsync(key);
  } catch {
    return null;
  }
}

/**
 * Write a token to the secure keychain.
 */
export async function setSecureItem(key: string, value: string): Promise<void> {
  try {
    await SecureStore.setItemAsync(key, value);
  } catch (error) {
    console.error("SecureStore write failed:", error);
    throw error;
  }
}

/**
 * Remove a token from the secure keychain.
 */
export async function removeSecureItem(key: string): Promise<void> {
  try {
    await SecureStore.deleteItemAsync(key);
  } catch {
    // Ignore — key may not exist
  }
}

/**
 * Migrate tokens from AsyncStorage to SecureStore (one-time).
 * Called on app startup so existing users don't lose their session.
 */
export async function migrateTokensIfNeeded(): Promise<void> {
  const AsyncStorage = (await import("@react-native-async-storage/async-storage")).default;

  for (const key of [STORAGE_KEYS.ACCESS_TOKEN, STORAGE_KEYS.REFRESH_TOKEN]) {
    const existing = await SecureStore.getItemAsync(key).catch(() => null);
    if (existing) continue; // Already migrated

    const legacy = await AsyncStorage.getItem(key).catch(() => null);
    if (legacy) {
      await SecureStore.setItemAsync(key, legacy);
      await AsyncStorage.removeItem(key); // Clean up insecure copy
    }
  }
}
