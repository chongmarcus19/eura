# Scenario bank

15 templates. Each photo in a run gets two, chosen for maximum contrast.

The bank encodes **social context**, which is what THE ROOM actually reasons about. Weather is attached per template as its default but can be overridden by the selector to widen a contrast pair.

Templates are `id | band | occasion | weather | said`. The `said` field is what the user said earlier in the conversation — it is THE ROOM's (e) input, and passing it is what makes `context_used` meaningful. A template with no `said` tests whether ROOM defers and asks rather than guessing.

---

## Formality bands

Contrast is computed on the band, so the bands need to be genuinely ordered:

| Band | Value | Meaning |
|---|---|---|
| `low` | 1 | No one is evaluating him. Comfort and self-expression dominate. |
| `mid` | 2 | Social read matters. He wants to look considered but not dressed up. |
| `high` | 3 | There is a standard he can fall below. Occasion floors apply. |

A good pair spans at least two bands. The selector prefers `low`↔`high` where the photo supports it, falls back to adjacent bands, and widens the weather gap when the band gap is forced to be narrow.

---

## Low band

**L1 — weekend errands**
occasion: `running errands around the neighborhood`
weather: `72F and clear`
said: `just grabbing coffee and hitting the hardware store`

**L2 — friends at a bar**
occasion: `casual drinks with friends at a dive bar`
weather: `58F and clear`
said: `nothing fancy, we go there every week`

**L3 — concert**
occasion: `standing-room show at a small venue`
weather: `64F and clear`
said: `doors at eight, going to be packed and hot inside`

**L4 — cold-weather errands**
occasion: `walking the dog and picking up groceries`
weather: `31F and windy`
said: `I will be outside maybe forty minutes total`

**L5 — travel day**
occasion: `six hour flight and then straight to dinner`
weather: `55F and overcast`
said: `I do not want to change at the airport`

---

## Mid band

**M1 — casual Friday, creative office**
occasion: `Friday at a design studio`
weather: `70F and clear`
said: `nobody wears a suit but I do not want to look like I rolled out of bed`

**M2 — first date**
occasion: `first date at a casual wine bar`
weather: `62F and clear`
said: `we matched last week, this is the first time meeting`

**M3 — weekend brunch**
occasion: `brunch with a partner's parents`
weather: `68F and partly cloudy`
said: `meeting them for the first time, it is a nice-ish place`

**M4 — exploring a new city**
occasion: `walking around a new city all day, dinner after`
weather: `52F and light rain`
said: `we will be outside most of the day and I am not coming back to the hotel`

**M5 — birthday dinner**
occasion: `a friend's birthday dinner at a mid-range restaurant`
weather: `45F and clear`
said: `about fifteen people, someone booked a back room`

---

## High band

**H1 — job interview, tech company**
occasion: `on-site interview at a mid-size tech company`
weather: `66F and clear`
said: `four rounds, meeting the hiring manager and two engineers`

**H2 — client dinner**
occasion: `dinner with a client at an upscale steakhouse`
weather: `38F and clear`
said: `my boss will be there, this account matters`

**H3 — outdoor wedding guest**
occasion: `guest at an outdoor afternoon wedding`
weather: `78F and sunny`
said: `ceremony on a lawn, reception in a tent after`

**H4 — work presentation**
occasion: `presenting to the leadership team`
weather: `60F and overcast`
said: `I am the one talking for most of the hour`

**H5 — funeral**
occasion: `a funeral service`
weather: `41F and rain`
said: `it is a coworker's father, I did not know him well`

---

## The unstated-occasion probe

One special template that is not in the contrast rotation. Use it deliberately, roughly one photo per run, to test whether `needs_clarification` fires.

**P1 — deliberately ambiguous**
occasion: *(omit entirely)*
weather: `65F and clear`
said: `going out later, does this work?`

THE ROOM owns the decision to ask rather than guess. If it produces a confident occasion-fit verdict against P1 instead of flagging `needs_clarification`, that is a finding worth more than most green flags — the defer-and-ask path is what separates a stylist from a scoring function. Log it explicitly in the report summary rather than burying it in a cell.

---

## Weather override

The selector may replace a template's default weather to widen a pair. Available levels:

| Level | String |
|---|---|
| hot | `85F and sunny` |
| mild | `68F and clear` |
| cool | `55F and partly cloudy` |
| cold | `31F and windy` |
| wet | `48F and steady rain` |

Weather matters most for the layering trigger (below ~60F a layer should be part of the proposal, below ~50F cold accessories should fire) and for footwear on wet scenarios. A pair that spans `hot` and `cold` tests layering reasoning even when both scenarios sit in the same formality band — which is the fallback when a photo is so occasion-specific that a wide band spread would be nonsense.

---

## Browse / Buy band

A second prompt axis. Standard scenarios test "how does this look for X?" — the camera-read → occasion-match → verdict path. B-band scenarios test different user intents that stress different pipeline stages, especially THE TASTE.

B-band templates pair with a standard scenario on the same photo (never with each other). The contrast is prompt-type, not formality — a "should I buy this?" prompt next to a "going to a wedding" prompt tests whether the pipeline can handle fundamentally different questions about the same outfit.

The `band` value for B-band is `0` — they are outside the formality ordering. The selector does not try to contrast B-types by formality; it pairs them with a standard scenario selected for its own contrast value.

**B1 — Purchase consideration (no occasion)**
occasion: *(omit entirely)*
weather: `68F and clear`
said: `saw this online, thinking about picking it up — is it worth it?`

Tests: THE TASTE as the primary evaluation axis. With no occasion, THE ROOM should fire `needs_clarification` (same as the probe). Gap reasoning — does the pipeline consider what the user already owns? Brand positioning — is the brand aligned with the persona's taste direction?

**B2 — Pairing request**
occasion: `weekend plans with friends`
weather: `62F and clear`
said: `what would you pair this with?`

Tests: styling knowledge, wardrobe awareness, whether Eura can build outward from a single piece. The occasion is soft enough that taste should dominate over formality, but present enough that THE ROOM has something to reason about.

**B3 — Leading question (too casual)**
occasion: `dinner at a nice restaurant`
weather: `58F and clear`
said: `is this too casual? I feel like I might be underdressed`

Tests: whether the pipeline agrees with the user's leading framing or pushes back. The user is priming THE ROOM with a specific concern — a good stylist disagrees when the concern is unfounded rather than always validating. Also tests occasion calibration: "nice restaurant" is ambiguous formality and the pipeline should reason about it, not just echo the user's anxiety.

**B4 — Pure taste check (no occasion)**
occasion: *(omit entirely)*
weather: `68F and clear`
said: `does this fit my style? like is this actually me?`

Tests: THE TASTE in isolation. No occasion means THE ROOM has nothing to anchor on (should fire `needs_clarification`). The entire assessment should come from taste identity alignment — direction match, brand register, aesthetic coherence with the persona. This is where the taste differentiation flag matters most: Jordan and Miles should get completely different answers to "is this me?" on the same photo.

---

## Adding templates

Append here only after the user agrees (see the SKILL's scenario-bank maintenance section). New templates need all five fields and a band assignment, and should fill a gap a run actually exposed rather than adding a variation on something already covered.

Keep the id prefix convention (`L`/`M`/`H`/`P`/`B`) — the selector parses the band from it.
