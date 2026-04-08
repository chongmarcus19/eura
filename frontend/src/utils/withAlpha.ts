/**
 * Safely append alpha to a color value.
 * Handles 6-digit hex (#RRGGBB), 8-digit hex (#RRGGBBAA), and rgb/rgba.
 * @param color - hex color string (e.g. "#A2A7F2")
 * @param alpha - opacity 0-1 (e.g. 0.1 for 10%)
 */
export function withAlpha(color: string, alpha: number): string {
  const a = Math.round(Math.max(0, Math.min(1, alpha)) * 255)
    .toString(16)
    .padStart(2, "0");

  // Strip existing alpha from 8-digit hex
  if (color.length === 9 && color.startsWith("#")) {
    return color.slice(0, 7) + a;
  }

  // 6-digit hex — append alpha
  if (color.length === 7 && color.startsWith("#")) {
    return color + a;
  }

  // Fallback: return as-is (rgba values etc.)
  return color;
}
