/**
 * Post-Onboarding Bridge Hook
 *
 * Manages the three-beat bridge flow after onboarding:
 *   Beat 1: Style read + first outfit from mock closet
 *   Beat 2: User iterates (item swaps, scenario changes)
 *   Beat 3: Handoff to closet building
 *
 * All bridge copy lives here. References eura_persona.py for tone consistency
 * but does NOT import from it — single source of truth for bridge text.
 */

import { useState, useEffect, useRef, useCallback } from "react";
import { EURA_AUDIO } from "../assets/euraAudio";
import { useEuraLocation } from "./useEuraLocation";
import {
  consumePreGeneratedOutfit,
  generateBridgeOutfit,
  swapBridgeItem,
  getColorPalette,
  type ColorPalette,
  type BridgeOutfitResponse,
  type BridgeSwapResponse,
} from "../services/api/bridge.service";
import { getClosetCount } from "../services/api/closet.service";
import { generateOutfit, recordOutcome } from "../services/api/outfit.service";
import { trackItemSwap } from "../services/api/tracking.service";
import type { ClothingItem } from "../services/api/types";
import { useBridgeTTS } from "./useBridgeTTS";

// --- Phase types ---

export type BridgePhase =
  | "loading"
  | "style_read"
  | "first_outfit"
  | "iterating"
  | "handoff"
  | "adding"
  | "real_outfit"
  | "outfit_outcome"
  | "complete"
  | "dormant"
  | "inactive";

export interface UsePostOnboardingBridgeParams {
  fromOnboarding?: boolean;
  colorPalette?: ColorPalette;
  gender?: string;
  aestheticPicks?: string[];
}

export interface UsePostOnboardingBridgeReturn {
  phase: BridgePhase;
  styleRead: string | null;
  currentOutfit: BridgeOutfitResponse | null;
  isOutfitReady: boolean;
  isSwapping: boolean;
  swappingItemId: string | null;
  isRegenerating: boolean;
  euraComment: string | null;
  interactionCount: number;
  shouldTransition: boolean;
  latestItemComment: string | null;
  closetCount: number;
  realOutfit: any | null;
  realOutfitScore: number | null;
  currentOccasion: string;
  showCollage: boolean;
  isTTSSpeaking: boolean;

  // Actions
  handleSwapItem: (itemId: string) => Promise<void>;
  handleChangeScenario: (occasion: string) => Promise<void>;
  handleCommitLook: () => void;
  dismissCollage: () => void;
  advance: () => void;
  enterAddMode: () => void;
  skipToLater: () => void;
  onItemsAdded: (items: ClothingItem[]) => void;
  recordOutfitOutcome: (outcome: "wore" | "saved" | "rejected" | "tweaked") => Promise<void>;
}

// --- Style read templates ---
// Built from palette attributes. ~8 variants. No LLM call.
//
// Returns the display text AND the structured parts so TTS can play each
// segment from the matching pre-rendered bundled audio asset, synthesizing
// only the per-user color line at runtime.

interface StyleRead {
  text: string; // Concatenated display string
  seasonKey: string | null; // Matches EURA_AUDIO.bridge.seasonOpenerFor key (title case)
  aestheticKey: string | null; // Matches EURA_AUDIO.bridge.aestheticLineFor key
  colorLine: string; // Per-user dynamic — synthesize at runtime
}

function buildStyleRead(palette: ColorPalette, aesthetics: string[], gender: string): StyleRead {
  const { season, undertone, best_colors, depth, chroma } = palette;
  const topColors = (best_colors || []).slice(0, 3);
  const colorList = topColors.join(", ");
  const aesthetic = aesthetics.length > 0 ? aesthetics[0] : "clean";

  // Season-based opening
  const seasonOpeners: Record<string, string> = {
    "Warm Autumn": `You have Warm Autumn coloring — rich, earthy, and grounded.`,
    "Cool Winter": `You have Cool Winter coloring — sharp, high-contrast, and striking.`,
    "Warm Spring": `You have Warm Spring coloring — fresh, bright, and energizing.`,
    "Cool Summer": `You have Cool Summer coloring — soft, muted, and effortlessly elegant.`,
    "Deep Autumn": `Deep Autumn coloring — intense warmth with real depth.`,
    "Deep Winter": `Deep Winter coloring — bold contrast with cool undertones.`,
    "Light Spring": `Light Spring coloring — delicate warmth with a fresh glow.`,
    "Light Summer": `Light Summer coloring — gentle cool tones, soft and refined.`,
    "Soft Autumn": `Soft Autumn coloring — warm and understated, nothing too loud.`,
    "Soft Summer": `Soft Summer coloring — muted cool tones, quietly sophisticated.`,
    "Bright Spring": `Bright Spring coloring — clear, warm, and full of energy.`,
    "Bright Winter": `Bright Winter coloring — vivid contrast that commands attention.`,
  };

  const hasSeasonOpener = season in seasonOpeners;
  const opener =
    seasonOpeners[season] ||
    (season
      ? `Your ${season} coloring gives you a distinctive palette to work with.`
      : `I can already see you have a strong natural palette to work with.`);

  // Neutral-heavy aesthetics use black/grey/white as a foundation — don't promise
  // warm earth tones everywhere. Instead, frame palette colors as accents.
  const neutralAesthetics = new Set(["minimalist", "streetwear", "edgy"]);
  const isNeutralHeavy = neutralAesthetics.has(aesthetic);

  // Color insight — graceful fallback when best_colors is sparse or empty
  let colorLine = "";
  if (topColors.length >= 2) {
    if (isNeutralHeavy) {
      colorLine = `Refined neutrals are your base — and when you want to add warmth, ${colorList} are your power accents.`;
    } else {
      colorLine = `Colors like ${colorList} are where you'll look most intentional.`;
    }
  } else if (topColors.length === 1) {
    colorLine = `${topColors[0]} is going to be a signature color for you.`;
  } else if (undertone) {
    colorLine = `Your ${undertone} undertone means you can go ${undertone === "warm" ? "warmer and richer" : "cooler and crisper"} than you probably think.`;
  }

  // Aesthetic direction
  const aestheticLines: Record<string, string> = {
    minimalist: `You gravitate toward clean lines — that works with your coloring because the palette shows up in the details, not everywhere.`,
    streetwear: `Your streetwear instinct works here — neutrals keep it grounded, and your palette punches through in the right pieces.`,
    classic: `Classic sensibility, strong palette — you're the type where people notice you're well-dressed but can't pinpoint why.`,
    bohemian: `That bohemian pull makes sense — your coloring handles layered, textured looks without getting lost.`,
    edgy: `Edgy with ${undertone || "your"} undertones is a power move — the contrast between dark neutrals and your accent colors hits hard.`,
    preppy: `Preppy and ${season?.toLowerCase() || "your coloring"} is a natural fit — it'll feel effortless, not try-hard.`,
    athleisure: `Athletic-leaning style with purpose — your palette keeps it from reading lazy.`,
    rugged: `That rugged instinct works — your coloring handles earth tones and heavy textures naturally.`,
    "smart-casual": `Smart casual with your palette is effortless — polished without looking like you tried.`,
  };

  const hasAestheticLine = aesthetic in aestheticLines;
  const aestheticLine =
    aestheticLines[aesthetic] || `Your ${aesthetic} lean gives me a clear direction to work with.`;

  // Closing (static — matches bundled bridge/closing.mp3)
  const closing = `Let me show you what I mean.`;

  return {
    text: [opener, colorLine, aestheticLine, closing].filter(Boolean).join(" "),
    seasonKey: hasSeasonOpener ? season : null,
    aestheticKey: hasAestheticLine ? aesthetic : null,
    colorLine,
  };
}

// --- Item comment templates (during add phase) ---

function buildItemComment(item: ClothingItem, palette: ColorPalette): string {
  const color = item.color || "";
  const category = item.category || "";
  const bestColors = palette.best_colors || [];

  const isInPalette = bestColors.some((bc) => bc.toLowerCase() === color.toLowerCase());

  if (isInPalette) {
    const templates = [
      `${color} ${category} — right in your wheelhouse.`,
      `This is a core piece. ${color} is one of your power colors.`,
      `Nice. ${color} ${category} is exactly what your closet needs.`,
    ];
    return templates[Math.floor(Math.random() * templates.length)];
  }

  const neutrals = ["black", "white", "gray", "grey", "navy", "cream", "beige", "khaki"];
  const isNeutral = neutrals.some((n) => color.toLowerCase().includes(n));

  if (isNeutral) {
    return `Good foundation piece. Every closet needs solid ${color} ${category}.`;
  }

  return `Got it — ${color} ${category}. I'll factor this into your outfits.`;
}

// --- Eura opening lines ---

const OPENING_LINES = [
  "I styled this pretty casual — want me to dress it up, or should we swap something out?",
  "Here's where I'd start. Tap anything you'd change, or tell me where you're going.",
  "First instinct based on your palette. Anything feel off? Tap it.",
];

// --- Scenario chips context ---

export const SCENARIO_OPTIONS = [
  { label: "Dress it up", occasion: "dress it up" },
  { label: "Date night", occasion: "date night" },
  { label: "Work", occasion: "work" },
];

// Idle nudge removed — user controls pace.

// --- Feature flags ---
// Mock closet bridge outfit is deprecated (coaching-first product).
// When disabled: bridge flow goes style_read → handoff → adding, skipping
// first_outfit and iterating phases entirely. Default: disabled.
// Set EXPO_PUBLIC_BRIDGE_MOCK_OUTFIT_ENABLED=true to restore legacy flow.
const MOCK_OUTFIT_ENABLED = process.env.EXPO_PUBLIC_BRIDGE_MOCK_OUTFIT_ENABLED === "true";

// --- Transition / handoff lines ---
// Handoff line when mock outfit is shown (legacy). Acknowledges Eura's own closet.
const HANDOFF_LINE_WITH_MOCK =
  "I'm getting a feel for your taste already. But I'm working with my closet right now, not yours — it gets way better when I can see what you actually own. Want to add some pieces?";
// Handoff line when mock outfit is skipped. Goes straight to the real value —
// capturing the user's actual wardrobe.
const HANDOFF_LINE_NO_MOCK =
  "I've got a sense of your style already. To really dress you, I need to see what you actually own. Want to show me a few pieces?";
const HANDOFF_LINE = MOCK_OUTFIT_ENABLED ? HANDOFF_LINE_WITH_MOCK : HANDOFF_LINE_NO_MOCK;

// --- Gentle prompts for return visits (disabled) ---

// --- Hook ---

const STYLE_READ_MIN_DURATION_MS = 4000;
// "This is the look" button appears after 1 interaction

export function usePostOnboardingBridge(
  params: UsePostOnboardingBridgeParams,
): UsePostOnboardingBridgeReturn {
  const {
    fromOnboarding,
    colorPalette: navPalette,
    gender: navGender,
    aestheticPicks: navAesthetics,
  } = params;

  // Core state
  const [phase, setPhase] = useState<BridgePhase>("loading");
  const [palette, setPalette] = useState<ColorPalette | null>(navPalette || null);
  const [gender, setGender] = useState(navGender || "menswear");
  const [aestheticPicks, setAestheticPicks] = useState(navAesthetics || ["minimalist"]);

  // Style read — display text + structured parts for TTS sequencing
  const [styleRead, setStyleRead] = useState<string | null>(null);
  const styleReadPartsRef = useRef<{
    seasonKey: string | null;
    aestheticKey: string | null;
    colorLine: string;
  } | null>(null);
  const styleReadStartRef = useRef<number>(0);

  // Outfit state
  const [currentOutfit, setCurrentOutfit] = useState<BridgeOutfitResponse | null>(null);
  const [isOutfitReady, setIsOutfitReady] = useState(false);
  const [isSwapping, setIsSwapping] = useState(false);
  const [swappingItemId, setSwappingItemId] = useState<string | null>(null);
  const [isRegenerating, setIsRegenerating] = useState(false);
  const [currentOccasion, setCurrentOccasion] = useState("casual");

  // Interaction tracking
  const [euraComment, setEuraComment] = useState<string | null>(null);
  const [interactionCount, setInteractionCount] = useState(0);
  // shouldTransition kept for interface compat but no longer drives auto-advance
  const shouldTransition = false;

  // Add phase
  const [latestItemComment, setLatestItemComment] = useState<string | null>(null);
  const [addedItemCount, setAddedItemCount] = useState(0);

  // Real outfit (after adding items)
  const [realOutfit, setRealOutfit] = useState<any>(null);
  const [realOutfitScore, setRealOutfitScore] = useState<number | null>(null);

  // Collage
  const [showCollage, setShowCollage] = useState(false);
  const commitTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Return visit
  const [closetCount, setClosetCount] = useState(0);

  // TTS — Eura's voice during bridge.
  // `speak` hits backend proxy (Hume Octave) for dynamic text.
  // `playBundled` plays pre-rendered app assets (zero runtime cost).
  // `playSequence` mixes both — used for style read where most parts are bundled.
  const {
    speak: ttsSpeak,
    playBundled: ttsPlayBundled,
    playSequence: ttsPlaySequence,
    stop: ttsStop,
    isSpeaking: isTTSSpeaking,
  } = useBridgeTTS();

  // Location awareness — permission persists across sessions. Asked once,
  // conversationally, between style_read and handoff phases.
  const { permissionStatus: locationPermissionStatus, requestAndFetch: requestLocation } =
    useEuraLocation();

  // --- Initialization ---
  useEffect(() => {
    let cancelled = false;

    async function init() {
      console.log("[Bridge] init params:", {
        fromOnboarding,
        gender: navGender,
        aesthetics: navAesthetics,
        hasPalette: !!navPalette,
      });

      // Not from onboarding? Check if return visit with few items.
      if (!fromOnboarding) {
        try {
          const count = await getClosetCount();
          if (!cancelled) {
            setClosetCount(count);
            if (count >= 5) {
              setPhase("inactive");
            } else {
              setPhase("inactive");
            }
          }
        } catch {
          if (!cancelled) setPhase("inactive");
        }
        return;
      }

      // From onboarding — full bridge flow
      // Fetch palette if not passed via nav params
      let effectivePalette = navPalette || null;
      if (!effectivePalette) {
        try {
          effectivePalette = await getColorPalette();
          if (!cancelled) setPalette(effectivePalette);
        } catch {
          // No palette from server — use a generic fallback so bridge still works
          effectivePalette = null;
        }
      }

      // Build style read (skip if no palette — go straight to outfit)
      if (effectivePalette) {
        const sr = buildStyleRead(effectivePalette, aestheticPicks, gender);
        if (!cancelled) {
          setStyleRead(sr.text);
          styleReadPartsRef.current = {
            seasonKey: sr.seasonKey,
            aestheticKey: sr.aestheticKey,
            colorLine: sr.colorLine,
          };
          styleReadStartRef.current = Date.now();
          setPhase("style_read");
        }
      } else {
        // No palette — skip style read, show loading then jump to outfit
        if (!cancelled) {
          setPhase("style_read");
          styleReadStartRef.current = Date.now();
          setStyleRead(
            "I'm putting together your first look based on your style picks. Let's see what works.",
          );
          styleReadPartsRef.current = null; // No structured parts — speak as single dynamic line
        }
      }

      // Default palette for outfit generation when user skipped color analysis
      // Also update state so swap/scenario handlers have a non-null palette
      const outfitPalette = effectivePalette || {
        season: "",
        undertone: "",
        best_colors: [],
        avoid_colors: [],
        depth: "",
        chroma: "",
      };
      if (!cancelled) setPalette(outfitPalette);

      // Outfit generation — only when mock outfit flag is enabled.
      // When disabled (default, coaching-first), mark ready without fetching
      // so style_read → handoff transition fires immediately.
      if (!MOCK_OUTFIT_ENABLED) {
        if (!cancelled) setIsOutfitReady(true);
        return;
      }

      // Consume pre-generated outfit or generate on-demand
      const preGen = consumePreGeneratedOutfit();

      const onDemandRequest = {
        color_palette: outfitPalette,
        gender,
        aesthetic_picks: aestheticPicks,
        occasion: "casual",
      };

      let outfit: BridgeOutfitResponse | null = null;

      if (preGen) {
        // Race pre-gen against a 12s timeout
        try {
          outfit = await Promise.race([
            preGen,
            new Promise<never>((_, reject) =>
              setTimeout(() => reject(new Error("Pre-gen timeout")), 12000),
            ),
          ]);
        } catch (e) {
          console.warn("[Bridge] Pre-gen failed, falling back to on-demand:", e);
        }
      }

      // Fallback: on-demand generation (covers: no preGen, preGen timeout, preGen error)
      if (!outfit) {
        try {
          outfit = await generateBridgeOutfit(onDemandRequest);
        } catch (err) {
          console.warn("[Bridge] On-demand generation also failed:", err);
          if (!cancelled) setPhase("inactive");
          return;
        }
      }

      if (!cancelled) {
        setCurrentOutfit(outfit);
        setIsOutfitReady(true);
      }
    }

    init();
    return () => {
      cancelled = true;
      if (commitTimerRef.current) clearTimeout(commitTimerRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []); // Mount-only

  // --- TTS: play style read when phase enters style_read ---
  // Also stop any playing TTS on every phase change so voice doesn't carry over.
  //
  // When we have structured parts (user's season + aesthetic match our bundled
  // set), play a sequence: bundled season → dynamic color line → bundled
  // aesthetic → bundled closing. Same Eura voice for all 4 — seamless stitch.
  //
  // Fallback: if parts missing (unusual season/aesthetic or no palette), speak
  // the whole styleRead as one dynamic synthesis.
  useEffect(() => {
    ttsStop();
    if (phase !== "style_read" || !styleRead) return;

    const parts = styleReadPartsRef.current;
    const seasonAsset = EURA_AUDIO.bridge.seasonOpenerFor(parts?.seasonKey);
    const aestheticAsset = EURA_AUDIO.bridge.aestheticLineFor(parts?.aestheticKey);

    if (parts && seasonAsset && aestheticAsset) {
      const sequence: Array<{ bundled: number } | { text: string }> = [{ bundled: seasonAsset }];
      if (parts.colorLine) sequence.push({ text: parts.colorLine });
      sequence.push({ bundled: aestheticAsset });
      sequence.push({ bundled: EURA_AUDIO.bridge.closing });
      ttsPlaySequence(sequence);
    } else {
      // Fallback — synthesize the whole thing dynamically
      ttsSpeak(styleRead);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, styleRead]);

  // --- Style read → next phase transition ---
  // Sequence after style_read:
  //   1. (If we haven't asked yet) Eura speaks the location ask, then iOS
  //      system prompt fires. User decision is cached — we never re-prompt.
  //   2. Advance to first_outfit (legacy) or handoff (coaching-first default).
  //
  // Location ask only fires if permission is "unknown". If user already
  // granted or denied, skip straight to the next phase.
  useEffect(() => {
    if (phase !== "style_read" || !isOutfitReady) return;

    const elapsed = Date.now() - styleReadStartRef.current;
    const remaining = Math.max(0, STYLE_READ_MIN_DURATION_MS - elapsed);

    let cancelled = false;

    const timer = setTimeout(async () => {
      // Step 1: location ask (only if we haven't asked yet this install)
      if (locationPermissionStatus === "unknown") {
        try {
          await ttsPlayBundled(EURA_AUDIO.bridge.locationAsk);
          if (cancelled) return;
          // Fire iOS permission prompt. Don't block on user decision —
          // the bridge advances regardless. Location is a nice-to-have.
          requestLocation().catch(() => {
            // swallow — useEuraLocation logs internally
          });
        } catch (err) {
          console.warn("[Bridge] location ask playback failed:", err);
        }
      }

      if (cancelled) return;

      // Step 2: advance to next phase
      if (MOCK_OUTFIT_ENABLED) {
        const opening = OPENING_LINES[Math.floor(Math.random() * OPENING_LINES.length)];
        setEuraComment(opening);
        ttsSpeak(opening);
        setPhase("first_outfit");
      } else {
        // Skip first_outfit/iterating — go straight to handoff prompting real closet.
        // HANDOFF_LINE_NO_MOCK is pre-rendered in bundled assets.
        setEuraComment(HANDOFF_LINE);
        ttsPlayBundled(EURA_AUDIO.bridge.handoff);
        setPhase("handoff");
      }
    }, remaining);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, isOutfitReady, locationPermissionStatus]);

  // Idle timer removed — user controls pace via "This is the look" button.

  // Proactive transition removed — user controls pace via "This is the look" button.
  // The button appears after interactionCount >= 1.

  // --- Actions ---

  const handleSwapItem = useCallback(
    async (itemId: string) => {
      if (swappingItemId || isRegenerating || !currentOutfit || !palette) return;

      setSwappingItemId(itemId);
      setIsSwapping(true);

      // Move to iterating phase if still on first_outfit
      if (phase === "first_outfit") setPhase("iterating");

      try {
        const result: BridgeSwapResponse = await swapBridgeItem({
          current_outfit_item_ids: currentOutfit.items.map((i) => i.id),
          swap_out_item_id: itemId,
          color_palette: palette,
          gender,
          aesthetic_picks: aestheticPicks,
        });

        setCurrentOutfit((prev) =>
          prev
            ? {
                ...prev,
                items: result.updatedOutfit.items,
              }
            : prev,
        );
        setEuraComment(result.comment);
        ttsSpeak(result.comment);
        setInteractionCount((prev) => prev + 1);
        trackItemSwap(
          result.updatedOutfit.items.map((i: { id: string }) => i.id),
          itemId,
          result.updatedOutfit.items.find(
            (i: { id: string }) => !currentOutfit!.items.some((o) => o.id === i.id),
          )?.id,
        );
      } catch (err) {
        console.warn("Bridge swap failed:", err);
        setEuraComment("Hmm, couldn't find a good swap. Try a different piece.");
      } finally {
        setSwappingItemId(null);
        setIsSwapping(false);
      }
    },
    [swappingItemId, isRegenerating, currentOutfit, palette, gender, aestheticPicks, phase],
  );

  const handleChangeScenario = useCallback(
    async (occasion: string) => {
      if (isRegenerating || swappingItemId || !palette) return;

      setIsRegenerating(true);
      setCurrentOccasion(occasion);

      // Move to iterating phase if still on first_outfit
      if (phase === "first_outfit") setPhase("iterating");

      try {
        const result = await generateBridgeOutfit({
          color_palette: palette,
          gender,
          aesthetic_picks: aestheticPicks,
          occasion,
        });

        setCurrentOutfit(result);
        setInteractionCount((prev) => prev + 1);

        // Scenario-specific comment
        const scenarioComments: Record<string, string> = {
          casual: "Dialed it down — this feels easy but still intentional.",
          "more casual": "Stripped it back — comfort first, but still put together.",
          "date night": "Date-ready. Just enough effort to look like you didn't try too hard.",
          work: "Professional but still you. No costume vibes.",
          "dress it up": "Stepped it up — this could go to dinner or an event.",
        };
        const comment = scenarioComments[occasion] || `Restyled for ${occasion}.`;
        setEuraComment(comment);
        ttsSpeak(comment);
        // TODO: logBridgeInteraction({ interaction_type: 'change_scenario', occasion })
      } catch (err) {
        console.warn("Bridge scenario change failed:", err);
        setEuraComment("That didn't work — try another option.");
      } finally {
        setIsRegenerating(false);
      }
    },
    [isRegenerating, swappingItemId, palette, gender, aestheticPicks, phase],
  );

  const advance = useCallback(() => {
    switch (phase) {
      case "first_outfit":
      case "iterating":
        setPhase("handoff");
        break;
      case "handoff":
        setPhase("adding");
        break;
      case "real_outfit":
        setPhase("outfit_outcome");
        break;
      case "outfit_outcome":
        setPhase("complete");
        break;
      default:
        break;
    }
  }, [phase]);

  const handleCommitLook = useCallback(() => {
    ttsStop();
    setShowCollage(true);
    const msg = "Love it!";
    setEuraComment(msg);
    ttsSpeak(msg);
    // Clear any previous commit timer
    if (commitTimerRef.current) clearTimeout(commitTimerRef.current);
    // User advances manually via "Continue" button — no auto-advance timer
  }, []);

  const dismissCollage = useCallback(() => {
    ttsStop();
    if (commitTimerRef.current) {
      clearTimeout(commitTimerRef.current);
      commitTimerRef.current = null;
    }
    setShowCollage(false);
    const handoffMsg = HANDOFF_LINE;
    setEuraComment(handoffMsg);
    // Only the NO_MOCK handoff is pre-rendered. The WITH_MOCK variant (legacy,
    // enabled when MOCK_OUTFIT_ENABLED=true) still hits the dynamic endpoint.
    if (!MOCK_OUTFIT_ENABLED) {
      ttsPlayBundled(EURA_AUDIO.bridge.handoff);
    } else {
      ttsSpeak(handoffMsg);
    }
    setPhase("handoff");
  }, []);

  const enterAddMode = useCallback(() => {
    ttsStop();
    setPhase("adding");
    const msg = "Point your camera at your clothes and tap to capture — I'll take it from there.";
    setLatestItemComment(msg);
    // Auto-clear after 5 seconds so it doesn't persist indefinitely
    setTimeout(() => {
      setLatestItemComment((prev) => (prev === msg ? null : prev));
    }, 5000);
  }, []);

  const skipToLater = useCallback(() => {
    ttsStop();
    setPhase("complete");
  }, []);

  const generateRealOutfit = useCallback(async () => {
    try {
      const result = await generateOutfit({
        occasion: "casual",
        preferences: {
          style: aestheticPicks[0],
        },
      });

      if (result.suggestions && result.suggestions.length > 0) {
        const topSuggestion = result.suggestions[0];
        setRealOutfit(topSuggestion);
        setRealOutfitScore(topSuggestion.matchScore ?? null);
        setPhase("real_outfit");
      } else {
        setPhase("complete");
      }
    } catch (err) {
      console.warn("Real outfit generation failed:", err);
      setPhase("complete");
    }
  }, [aestheticPicks]);

  // Ref to always hold the latest generateRealOutfit — avoids stale closure
  // in onItemsAdded which is passed to useAddMode (doesn't re-init on every render)
  const generateRealOutfitRef = useRef(generateRealOutfit);
  generateRealOutfitRef.current = generateRealOutfit;

  const onItemsAdded = useCallback(
    (items: ClothingItem[]) => {
      if (!palette) return;

      // Show comment for most recent item
      if (items.length > 0) {
        const latestItem = items[items.length - 1];
        setLatestItemComment(buildItemComment(latestItem, palette));
      }

      setAddedItemCount((prev) => {
        const newCount = prev + items.length;
        setClosetCount((c) => c + items.length);

        // Auto-generate real outfit at 5+ items (phase-independent — count is source of truth)
        // Only trigger if we haven't already generated one
        if (newCount >= 5 && !realOutfit) {
          generateRealOutfitRef.current();
        }

        return newCount;
      });
    },
    [palette, realOutfit],
  );

  const handleRecordOutcome = useCallback(
    async (outcome: "wore" | "saved" | "rejected" | "tweaked") => {
      if (!realOutfit?.outfit?.id) return;

      try {
        await recordOutcome(realOutfit.outfit.id, outcome);
      } catch (err) {
        console.warn("Failed to record outcome:", err);
      }
      setPhase("complete");
    },
    [realOutfit],
  );

  return {
    phase,
    styleRead,
    currentOutfit,
    isOutfitReady,
    isSwapping,
    swappingItemId,
    isRegenerating,
    euraComment,
    interactionCount,
    shouldTransition,
    latestItemComment,
    closetCount,
    realOutfit,
    realOutfitScore,
    currentOccasion,
    showCollage,
    isTTSSpeaking,

    handleSwapItem,
    handleChangeScenario,
    handleCommitLook,
    dismissCollage,
    advance,
    enterAddMode,
    skipToLater,
    onItemsAdded,
    recordOutfitOutcome: handleRecordOutcome,
  };
}
