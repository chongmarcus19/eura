import { type ClassValue, clsx } from "clsx";

/**
 * Utility function for merging class names
 * Used to combine Tailwind classes with conditional styling
 */
export function cn(...inputs: ClassValue[]) {
  return clsx(inputs);
}
