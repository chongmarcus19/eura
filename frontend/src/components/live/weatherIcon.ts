/**
 * Weather / season → an icon from the app's own icon set, for the ambient glance
 * on the live screen.
 *
 * WHY NOT EMOJI. The first cut of this used emoji, and they were wrong for two
 * reasons. The shallow one is that they could not be verified: emoji render as
 * empty boxes on the iOS simulator, so the one element the component is made of
 * was the one element nobody could look at before shipping. The real one is that
 * emoji are Apple's artwork. Every other glyph in this app is a lucide line icon
 * at the same hairline weight as the constellation curves in the backdrop, and a
 * full-colour cartoon sun in the top-left corner would have been the single
 * element on the screen not drawn in Eura's language.
 *
 * Pure, and deliberately kept out of the component: the mapping is the part with
 * real edge cases (28 upstream codes, night, a southern-hemisphere January) and
 * the part worth testing without mounting anything.
 */

import {
  Cloud,
  CloudDrizzle,
  CloudFog,
  CloudHail,
  CloudLightning,
  CloudMoon,
  CloudRain,
  CloudRainWind,
  CloudSnow,
  CloudSun,
  Cloudy,
  Flower2,
  Leaf,
  Moon,
  Snowflake,
  Sun,
  type LucideIcon,
} from "lucide-react-native";

/**
 * Tomorrow.io weather codes.
 * Mirrors WEATHER_CODES in backend/services/research/research_service.py — if a
 * code is added there, add it here. An unmapped code is not a bug, it falls back
 * to the season, which is why this can afford to lag by a deploy.
 */
export const WEATHER_ICON: Record<number, LucideIcon> = {
  1000: Sun, // Clear — swapped for the moon after dark, see NIGHT_SWAP
  1100: Sun, // Mostly Clear
  1101: CloudSun, // Partly Cloudy
  1102: Cloudy, // Mostly Cloudy
  1001: Cloud, // Cloudy
  2000: CloudFog, // Fog
  2100: CloudFog, // Light Fog
  4000: CloudDrizzle, // Drizzle
  4200: CloudDrizzle, // Light Rain
  4001: CloudRain, // Rain
  4201: CloudRainWind, // Heavy Rain
  5000: CloudSnow, // Snow
  5001: Snowflake, // Flurries
  5100: CloudSnow, // Light Snow
  5101: CloudSnow, // Heavy Snow
  6000: CloudHail, // Freezing Drizzle
  6001: CloudHail, // Freezing Rain
  6200: CloudHail, // Light Freezing Rain
  6201: CloudHail, // Heavy Freezing Rain
  7000: CloudHail, // Ice Pellets
  7101: CloudHail, // Heavy Ice Pellets
  7102: CloudHail, // Light Ice Pellets
  8000: CloudLightning, // Thunderstorm
};

/**
 * Season names as backend/services/agent/agent_tools.py get_current_season emits
 * them — twelve months collapsed onto four icons. This is the fallback path:
 * what the chip shows when the user has no location set, or when the weather
 * lookup is unavailable.
 */
export const SEASON_ICON: Record<string, LucideIcon> = {
  early_spring: Flower2,
  spring: Flower2,
  late_spring: Flower2,
  summer: Sun,
  late_summer: Sun,
  early_fall: Leaf,
  fall: Leaf,
  late_fall: Leaf,
  winter: Snowflake,
};

/**
 * The only codes that read wrong after dark. A raincloud or a snowflake is the
 * same shape at any hour — it is specifically the sun that lies.
 */
const NIGHT_SWAP = new Map<number, LucideIcon>([
  [1000, Moon], // Clear
  [1100, Moon], // Mostly Clear
  [1101, CloudMoon], // Partly Cloudy
]);

/**
 * Clear skies after dark are a moon, not a sun.
 *
 * Uses the DEVICE's clock, not the location's. They disagree only for someone
 * whose phone is in a different timezone from the city they set — and in that
 * case the device clock is still the better of the two, because the chip sits on
 * a screen the user is looking at now. Showing them a sun at their midnight
 * because it is noon in the city they picked would be the stranger error.
 */
const NIGHT_START_HOUR = 19;
const NIGHT_END_HOUR = 6;

export function isNight(hour: number): boolean {
  return hour >= NIGHT_START_HOUR || hour < NIGHT_END_HOUR;
}

export interface WeatherGlanceData {
  hasLocation: boolean;
  label: string | null;
  weatherCode: number | null;
  description: string | null;
  temperatureF: number | null;
  feelsLikeF: number | null;
  season: string | null;
}

/**
 * The icon to show, or null when there is nothing honest to show.
 *
 * Order is deliberate: real conditions beat the season, and the season beats
 * nothing. Null happens only when the server gave us neither — a case the chip
 * renders as absence rather than as a placeholder, because a grey box in the
 * corner of a voice screen is worse than an empty corner.
 */
export function pickWeatherIcon(data: WeatherGlanceData | null, hour: number): LucideIcon | null {
  if (!data) return null;

  if (data.weatherCode != null) {
    const icon = WEATHER_ICON[data.weatherCode];
    if (icon) {
      if (isNight(hour)) {
        const nightIcon = NIGHT_SWAP.get(data.weatherCode);
        if (nightIcon) return nightIcon;
      }
      return icon;
    }
  }

  if (data.season) {
    const seasonal = SEASON_ICON[data.season];
    if (seasonal) return seasonal;
  }

  return null;
}

/**
 * The temperature as it should read beside the icon, or null when we have none.
 *
 * `temperatureF` and not `feelsLikeF`: the number next to a sun is read as "what
 * it is", and a 54° that says 47° because of wind invites the user to think the
 * chip is broken. Eura still coaches on feels-like — that is what the outfit
 * advice is built from — but the two numbers serve different jobs.
 */
export function formatGlanceTemperature(data: WeatherGlanceData | null): string | null {
  if (!data || data.temperatureF == null) return null;
  return `${Math.round(data.temperatureF)}°`;
}
