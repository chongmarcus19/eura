import * as Haptics from "expo-haptics";

/**
 * Haptics are an enhancement, never a requirement for completing an action.
 * Older native builds may not contain the module and can throw synchronously,
 * while supported devices can still reject the returned promise.
 */
function triggerHaptic(effect: () => Promise<void>): void {
  try {
    void effect().catch(() => {});
  } catch {
    // Keep the interaction working when haptics are unavailable.
  }
}

export function selectionHaptic(): void {
  triggerHaptic(() => Haptics.selectionAsync());
}

export function lightImpactHaptic(): void {
  triggerHaptic(() => Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light));
}

export function mediumImpactHaptic(): void {
  triggerHaptic(() => Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium));
}

export function errorHaptic(): void {
  triggerHaptic(() => Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error));
}
