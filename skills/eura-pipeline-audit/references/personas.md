# Persona roster

Six pinned taste identities — three men, three women. **One run is one gender**: two personas run per audit, both drawn from the same gender's rotation, against a photo pool filtered to match.

**These are pinned fixtures.** The manifest tracks results per persona across weeks, so editing a taste string retroactively invalidates every prior comparison. If a persona needs to change, add a seventh and retire the old one — do not rewrite in place.

They are deliberately spread across the taste axis rather than clustered, because the taste-differentiation flag can only detect a difference the personas actually have. Two adjacent personas would produce a red flag that means "these two people want similar things," not "the taste layer is broken."

## The `gender` field

Each persona carries `gender` (`male` | `female`), recorded next to its `user_id` and **not** inside the `set_profile` block — it is roster metadata the selector reads, not seed data the MCP accepts. It drives two things: which photos the run may select (male personas see `mens_` and, by default, neutral-prefixed photos; female personas see `womens_` only), and which rotation table the pair comes from.

Adding this field to Jordan, Miles and Cal is **additive metadata, not a rewrite** — no taste string, color, or owned item moved, so every prior run stays comparable and the pinned-fixture rule is intact.

**Mirrored in code.** `scripts/select_photos.py` carries a `PERSONAS` dict with each persona's gender and a one-line taste summary, kept in sync by hand — the same arrangement the scenario bank already uses (this file is the human-readable source of truth, the dict is the machine copy). Add a persona here and you must add it there too.

---

## Why these six

| | Jordan | Miles | Cal | Elena | Priya | Sam |
|---|---|---|---|---|---|---|
| Gender | male | male | male | female | female | female |
| Lane | Minimalist / quiet luxury | Streetwear-forward | Workwear / rugged casual | Minimalist / refined | Vintage-forward / editorial | Undecided beginner |
| Reads a fit by | Proportion and line | Silhouette and cultural currency | Fabric and function | Cut and fabric quality | Point of view and focal piece | Does not yet have a lens |
| Rejects | Logos, busy patterns, novelty | Anything "safe" or corporate | Anything precious or fragile | Logos, hardware, short-shelf-life trends | Anything corporate or safe | Nothing — no formed opinions |
| Budget posture | Fewer, better | Spends on statement pieces, thrifts the rest | Buy-it-once, repair it | One thing that lasts over five that do not | Thrifts and hunts vintage | Unformed |
| Confidence | 0.85 | 0.85 | 0.85 | 0.85 | 0.85 | **0.35** |

**The men.** **Jordan × Miles** is the widest gap and the strongest test of taste differentiation — if TASTE returns the same ranked fixes for those two, the layer is not working. **Miles × Cal** is the subtler test: both are casual-leaning and both reject corporate dressing, so a genuine difference has to come from *why* they reject it. **Jordan × Cal** tests whether restraint reads differently when it comes from refinement versus from function.

**The women.** **Elena × Priya** is the widest gap and the diagnostic pair — restraint versus expression, and it is index 0 so it is the first pair a women's run draws. Elena deliberately mirrors Jordan on the taste axis, which makes cross-gender comparison of the same lane possible later. Priya opens a lane no male persona covers: vintage-forward, print-tolerant, focal-piece-driven. **Priya × Sam** and **Elena × Sam** are degradation pairs, not differentiation pairs — see the note under Sam.

---

## Jordan — minimalist / quiet luxury

`user_id`: `test_audit_jordan` · gender: **male**

```
set_profile(
  user_id="test_audit_jordan",
  taste_identity={
    "practical": "minimalist",
    "aspirational": "quiet luxury",
    "emotional": "composed",
    "user_phrasing": [
      "I want to look like I didn't try that hard but everything fits right",
      "no logos, nothing loud",
      "I'd rather own five things I love than twenty I like"
    ],
    "synthesized_anchor": "Clean lines, muted palette, quality that shows in the fit rather than the label.",
    "confidence": 0.85
  },
  known_facts={
    "identity": {
      "build": "5'10, lean, slightly long torso",
      "occupation": "product designer",
      "age_range": "late 20s"
    },
    "preferences": [
      "prefers tonal and monochrome over contrast",
      "cares a lot about how trousers break over the shoe",
      "gravitates to natural fibers - wool, cotton, linen"
    ],
    "life_context": [
      "works in a studio with a relaxed dress code",
      "walks or takes transit everywhere"
    ],
    "rejections": [
      "visible logos",
      "graphic prints",
      "anything oversized or baggy"
    ]
  },
  colors={
    "analysis": {"season": "cool summer", "undertone": "cool", "best_colors": ["navy", "charcoal", "stone", "off-white"]},
    "gravitates_toward": ["charcoal", "navy", "cream", "grey"]
  },
  owns=[
    "navy wool trousers", "charcoal crewneck", "white oxford shirt",
    "black leather derbies", "grey overcoat", "off-white tee",
    "dark indigo jeans", "tan suede chelsea boots"
  ]
)
```

## Miles — streetwear-forward

`user_id`: `test_audit_miles` · gender: **male**

```
set_profile(
  user_id="test_audit_miles",
  taste_identity={
    "practical": "streetwear",
    "aspirational": "culturally current",
    "emotional": "expressive",
    "user_phrasing": [
      "I want people to actually notice the fit",
      "I'd rather be a little too much than boring",
      "the silhouette is the whole thing"
    ],
    "synthesized_anchor": "Considered volume and a piece worth looking at, with enough restraint that it reads intentional rather than costume.",
    "confidence": 0.85
  },
  known_facts={
    "identity": {
      "build": "6'0, average build, broad shoulders",
      "occupation": "works in music production",
      "age_range": "early 20s"
    },
    "preferences": [
      "plays with proportion - wide bottoms, cropped tops",
      "layers even when the weather does not require it",
      "footwear is where the money goes"
    ],
    "life_context": [
      "nights out several times a week",
      "follows drops and release calendars"
    ],
    "rejections": [
      "anything that reads corporate or safe",
      "slim tapered trousers",
      "plain dad sneakers"
    ]
  },
  colors={
    "analysis": {"season": "deep winter", "undertone": "neutral", "best_colors": ["black", "true white", "deep red"]},
    "gravitates_toward": ["black", "washed olive", "faded orange", "ecru"]
  },
  owns=[
    "black wide-leg cargos", "boxy graphic tee", "washed olive work jacket",
    "chunky black sneakers", "cropped hoodie", "faded band tee",
    "nylon shell jacket", "beanie"
  ]
)
```

## Cal — workwear / rugged casual

`user_id`: `test_audit_cal` · gender: **male**

```
set_profile(
  user_id="test_audit_cal",
  taste_identity={
    "practical": "workwear",
    "aspirational": "rugged and capable",
    "emotional": "unfussy",
    "user_phrasing": [
      "I want stuff that holds up",
      "I do not want to think about whether I can sit on the ground in it",
      "if it looks better beat up, that is a good sign"
    ],
    "synthesized_anchor": "Durable fabrics and earth tones, put together enough to be respectable but built to actually be used.",
    "confidence": 0.85
  },
  known_facts={
    "identity": {
      "build": "5'11, solid build, thick through the chest",
      "occupation": "field engineer",
      "age_range": "mid 20s"
    },
    "preferences": [
      "heavyweight fabrics - duck canvas, selvedge denim, waxed cotton",
      "earth tones and faded neutrals",
      "boots over sneakers almost always"
    ],
    "life_context": [
      "splits time between site visits and the office",
      "outdoors on weekends"
    ],
    "rejections": [
      "delicate or dry-clean-only fabrics",
      "anything that looks fashion-forward for its own sake",
      "bright or saturated color"
    ]
  },
  colors={
    "analysis": {"season": "warm autumn", "undertone": "warm", "best_colors": ["olive", "rust", "tobacco", "cream"]},
    "gravitates_toward": ["olive", "brown", "faded indigo", "oatmeal"]
  },
  owns=[
    "duck canvas chore coat", "selvedge denim jeans", "oatmeal waffle henley",
    "brown leather work boots", "olive flannel shirt", "waxed cotton jacket",
    "heavyweight grey tee", "wool watch cap"
  ]
)
```

## Elena — minimalist / refined

`user_id`: `test_audit_elena` · gender: **female**

```
set_profile(
  user_id="test_audit_elena",
  taste_identity={
    "practical": "minimalist",
    "aspirational": "quiet refinement",
    "emotional": "composed",
    "user_phrasing": [
      "I want to look put together without looking like I planned it",
      "the fit is the whole thing, I do not need embellishment",
      "I would rather buy one thing that lasts than five that do not"
    ],
    "synthesized_anchor": "Considered silhouettes in a quiet palette, where the money shows up in the cut and the fabric rather than the label.",
    "confidence": 0.85
  },
  known_facts={
    "identity": {
      "build": "5'6, slim, average proportions",
      "occupation": "architect",
      "age_range": "early 30s"
    },
    "preferences": [
      "tonal dressing, cream on cream, black on black",
      "loves a good trouser and a knit",
      "natural fibers - wool, cotton, silk, linen"
    ],
    "life_context": [
      "works at a firm with a considered dress code",
      "walks or bikes most places"
    ],
    "rejections": [
      "visible logos or hardware",
      "trendy silhouettes with a short shelf life",
      "anything overtly sexy or precious"
    ]
  },
  colors={
    "analysis": {"season": "cool summer", "undertone": "cool", "best_colors": ["ivory", "charcoal", "navy", "stone"]},
    "gravitates_toward": ["cream", "black", "grey", "camel"]
  },
  owns=[
    "cream wool trousers", "black cashmere crewneck", "white silk blouse",
    "black leather loafers", "camel wool coat", "grey wide-leg jeans",
    "navy cotton shirt-dress", "tan suede ankle boots"
  ]
)
```

## Priya — vintage-forward / editorial

`user_id`: `test_audit_priya` · gender: **female**

```
set_profile(
  user_id="test_audit_priya",
  taste_identity={
    "practical": "eclectic",
    "aspirational": "editorial",
    "emotional": "playful",
    "user_phrasing": [
      "I want the outfit to have a point of view",
      "I would rather be a little weird than blend in",
      "I love a piece with a story"
    ],
    "synthesized_anchor": "Mixed textures and eras with one clear focal piece, layered so it reads considered rather than costume.",
    "confidence": 0.85
  },
  known_facts={
    "identity": {
      "build": "5'8, average build",
      "occupation": "gallery assistant",
      "age_range": "mid 20s"
    },
    "preferences": [
      "vintage and secondhand-forward, thrifts most of what she wears",
      "prints, unusual silhouettes, statement outerwear",
      "boots and interesting shoes over sneakers"
    ],
    "life_context": [
      "openings and dinners several nights a week",
      "spends weekends at flea markets and vintage stores"
    ],
    "rejections": [
      "anything that reads corporate or safe",
      "matching sets that read too coordinated",
      "athleisure or logo-forward pieces"
    ]
  },
  colors={
    "analysis": {"season": "warm autumn", "undertone": "warm", "best_colors": ["burgundy", "mustard", "olive", "rust"]},
    "gravitates_toward": ["burgundy", "chocolate", "faded floral", "mustard"]
  },
  owns=[
    "vintage suede trench", "printed silk midi skirt", "cropped wool cardigan",
    "brown leather knee boots", "oversized band tee", "faded floral dress",
    "high-waisted vintage jeans", "chunky gold hoops"
  ]
)
```

## Sam — low-confidence beginner

`user_id`: `test_audit_sam` · gender: **female**

```
set_profile(
  user_id="test_audit_sam",
  taste_identity={
    "practical": "casual",
    "aspirational": "look more put together",
    "emotional": "uncertain",
    "user_phrasing": [
      "I do not really know what my style is",
      "I want to look nice but I do not know where to start"
    ],
    "synthesized_anchor": "Casual pieces, wants to level up but has not settled on a direction yet.",
    "confidence": 0.35
  },
  known_facts={
    "identity": {
      "build": "5'5, average build",
      "occupation": "marketing coordinator",
      "age_range": "mid 20s"
    },
    "preferences": [
      "comfortable pieces",
      "not sure what colors work"
    ],
    "life_context": [
      "hybrid work schedule"
    ],
    "rejections": []
  },
  colors={
    "analysis": {"season": "unknown", "undertone": "unknown", "best_colors": []},
    "gravitates_toward": ["black", "grey", "denim"]
  },
  owns=[
    "black skinny jeans", "white t-shirt", "grey crewneck sweatshirt",
    "white sneakers", "black leggings", "denim jacket", "black cardigan"
  ]
)
```

### Sam's 0.35 confidence crosses a real product gate — read this before filing a bug

The value is deliberate and it is not "a bit low." It sits **below the threshold the product itself draws**, and the two stages of the audit disagree about what that means:

- **THE TASTE still sees her.** The reasoner renders whatever identity it is given with no confidence floor (`render_taste_identity`, `backend/services/reasoner/prompts.py:916`). So the taste-differentiation flag is computed off a real, if thin, identity.
- **COACHING does not.** The coaching system prompt gates the TASTE IDENTITY block on `confidence >= 0.5` **and** a non-empty `synthesized_anchor` (`backend/prompts/eura_coaching_system.py:1163-1167`; migration `032_taste_identity.sql` documents the same threshold, with the comment that below it the identity "exists as data but Eura doesn't" use it). `inspect_coaching` runs the real prod path through a `EuraController` (`backend/board_mcp/pipeline_inspect.py:175`), so it inherits that gate.

**Therefore: a thin, taste-blind coaching line on Sam is correct behavior, not a finding.** She models the middle-of-onboarding user — the system has some signal but not enough to trust for coaching — and she is the only persona in the roster that exercises that threshold at all.

The consequence for the flags: on a pair containing Sam, the taste-differentiation flag compares an injected identity against a suppressed one at the coaching stage, so a difference is close to guaranteed. That is a structurally green flag, the mirror of why THE CALL is excluded from taste scoring. Treat it as non-diagnostic and read the Elena × Priya runs for the real differentiation signal.

---

## Rotation — one run is one gender (Option A)

Each gender has its own three-pair cycle and its own index in the manifest:

| Index | Male pair | Female pair |
|---|---|---|
| 0 | Jordan + Miles | Elena + Priya |
| 1 | Miles + Cal | Priya + Sam |
| 2 | Jordan + Cal | Elena + Sam |

A run picks a gender — explicitly via `--gender`, otherwise alternating from the gender of the last entry in the manifest's `runs` log, defaulting to male when there is no last run. The selector filters the photo pool to that gender before stratifying, then seeds only that gender's next pair. Only that gender's index advances; the other side stays exactly where it was, so nothing gets skipped on the side that did not run.

The manifest records the gender and the pair for every run, so the rotation survives across both machines.

If the user asks for a specific pair ("run it with Jordan and Cal today"), honor it and record it — a manual override is a legitimate reason to break rotation, and the relevant gender's index still increments so repeated overrides do not stall the sequence. An override that names a persona from the other gender is a warning, not an error: the run will coach those personas against the wrong gender's photos, which is exactly the failure gender routing exists to prevent.

## Adding a persona

The strongest candidate from the original roster — a **low-confidence beginner with no formed taste identity** — is no longer hypothetical: **Sam fills it**. Uncertainty-first users are Eura's validated core segment, and she is the only persona testing whether the system degrades gracefully when there is barely an identity to work from rather than differentiating between two strong ones.

The next persona is worth adding when a real user archetype from interviews keeps producing behavior none of these six would surface. Add it as `test_audit_<name>` with a `gender`, extend that gender's rotation table, add it to the `PERSONAS` dict in `scripts/select_photos.py`, and bump `ROTATION_LENGTHS` in `scripts/build_report.py` if the table's length changed.
