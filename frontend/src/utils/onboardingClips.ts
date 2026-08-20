/**
 * onboardingClips — chips[] → clip selection for Beats 3 and 5.
 *
 * Two pure functions, no side effects, no I/O:
 *   laneClusterFor(chips)     → the Beat 3 reaction clip's lane
 *   readbackClipKeyFor(chips) → the Beat 5 readback clip's key
 *
 * Both are ORDER-INDEPENDENT. Tapping "minimalist" then "streetwear" must give
 * the same readback as "streetwear" then "minimalist" — a user who reorders two
 * taps and hears a different Eura has caught us assembling her from a lookup.
 *
 * Expansion is by DATA, not logic: adding a readback is one clip + one row in
 * READBACK_RULES. Nothing below needs a new branch. We ship 6 rules + a generic
 * against the spec's suggested 8-12, and grow from TestFlight evidence rather
 * than pre-recording a tail we cannot yet justify.
 *
 * VOCABULARY NOTE (decision D1 pending): these are the chip ids StyleStep
 * already ships, which are also what land in style_dna.aesthetic_references and
 * are read by mart + coaching. The design spec proposes a different set (clean /
 * minimal / workwear / relaxed). Until D1 resolves we match on the ids that
 * actually exist in stored user data — changing them without a migration map
 * orphans every value already written.
 */

export type LaneCluster = "clean" | "rugged" | "streetwear" | "classic" | "mixed";

/** Chip id → lane. A chip absent from this map contributes only to "mixed". */
const CHIP_LANES: Record<string, LaneCluster> = {
  minimalist: "clean",
  "smart-casual": "clean",
  rugged: "rugged",
  streetwear: "streetwear",
  athleisure: "streetwear",
  edgy: "streetwear",
  classic: "classic",
  preppy: "classic",
  // bohemian intentionally unmapped — no lane in the spec fits it, and forcing
  // it into one would make Eura react confidently to taste she hasn't placed.
};

/** Readback rules, walked in order. First rule whose `match` is fully present wins. */
const READBACK_RULES: ReadonlyArray<{ match: string[]; clip: string }> = [
  { match: ["minimalist", "smart-casual"], clip: "clean_minimal" },
  { match: ["minimalist", "streetwear"], clip: "clean_streetwear" },
  { match: ["classic", "smart-casual"], clip: "classic_smart" },
  { match: ["streetwear", "athleisure"], clip: "streetwear_relaxed" },
  { match: ["rugged", "streetwear"], clip: "rugged_street" },
  { match: ["rugged"], clip: "rugged_workwear" },
];

/** Lane → readback, used when no explicit rule matches but a lane dominates. */
const LANE_READBACKS: Record<Exclude<LaneCluster, "mixed">, string> = {
  clean: "clean_minimal",
  rugged: "rugged_workwear",
  streetwear: "streetwear_relaxed",
  classic: "classic_smart",
};

/** Readback for a chip set we can't place. Never a confident wrong guess. */
export const GENERIC_READBACK_KEY = "none";

function normalize(chips: string[] | undefined | null): string[] {
  if (!chips?.length) return [];
  // Sort so the result cannot depend on tap order; dedupe defensively.
  return Array.from(new Set(chips.filter(Boolean))).sort();
}

/** Tally lanes and return the single winner, or "mixed" on a tie / no signal. */
function dominantLane(chips: string[]): LaneCluster {
  const tally = new Map<LaneCluster, number>();
  for (const chip of chips) {
    const lane = CHIP_LANES[chip];
    if (lane) tally.set(lane, (tally.get(lane) ?? 0) + 1);
  }
  if (tally.size === 0) return "mixed";

  let best: LaneCluster = "mixed";
  let bestCount = 0;
  let tied = false;
  // Iterate the CHIP_LANES value order rather than Map insertion order so a tie
  // is detected deterministically regardless of how the chips arrived.
  for (const [lane, count] of tally) {
    if (count > bestCount) {
      best = lane;
      bestCount = count;
      tied = false;
    } else if (count === bestCount) {
      tied = true;
    }
  }
  return tied ? "mixed" : best;
}

/**
 * Beat 3 reaction lane. A genuinely mixed set gets the "mixed" clip
 * ("Interesting mix — I'll figure you out"), which is a real reaction, not a
 * failure state.
 */
export function laneClusterFor(chips: string[] | undefined | null): LaneCluster {
  return dominantLane(normalize(chips));
}

/**
 * Beat 5 readback key. Prefers the generic over a confident wrong match — a
 * mismatched readback at the aha moment costs more than a vague one.
 */
export function readbackClipKeyFor(chips: string[] | undefined | null): string {
  const sorted = normalize(chips);
  if (sorted.length === 0) return GENERIC_READBACK_KEY;

  const present = new Set(sorted);
  for (const rule of READBACK_RULES) {
    if (rule.match.every((chip) => present.has(chip))) return rule.clip;
  }

  const lane = dominantLane(sorted);
  return lane === "mixed" ? GENERIC_READBACK_KEY : LANE_READBACKS[lane];
}

/** Every clip key this module can return — used to assert bundle coverage. */
export const ALL_READBACK_KEYS: string[] = Array.from(
  new Set([
    ...READBACK_RULES.map((r) => r.clip),
    ...Object.values(LANE_READBACKS),
    GENERIC_READBACK_KEY,
  ]),
);
