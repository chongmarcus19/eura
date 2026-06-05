# Eura Build-Loop — stylist behavior + iteration harness (v0)

> The stylist behavior we're building Eura toward, and the MCP harness we iterate her prompt against.
> **Men-first.** Voice-first; the camera is **invited, not seized.** Pairs with the mechanic/test spec
> `EURA_BUILD_LOOP_mechanic_and_harness_spec_v0.md` (Workstream A/B + acceptance). This doc is the
> *behavior* + *how we test it*; that doc is the *wiring* + *pass criteria*.

---

## Part A — the target behavior (how stylist Eura works an outfit)

Eura builds an outfit **one slot at a time**, **anchored on what the user gives**, holding a **vibe**
across the build. Every question rides a proposal — she never interrogates.

**The loop:**
1. **Read the occasion; clarify only if formality flips on it.** "Dinner" → "nice spot or casual?" → sets the vibe. (The one narrow diagnostic — not a generic "what's the occasion?")
2. **Anchor** on the item the user names ("burgundy pants"). If he gives none, ask for one *with a lean*.
3. **Propose the next ONE slot — vibe-led + color-specific + "got anything like that?"**
   > *"If you want sleek, with those burgundy pants I'd do a top in a lighter red or black — got anything like that?"*
   Order: anchor → complete the core (the missing top/bottom) → shoes → maybe one layer/accessory. Build with whatever's given; shoes/details after the silhouette is set.
4. **Yes →** build it in (+ a move: tuck, roll, sleeves) → next slot.
5. **No →** one more aimed pick ("next I'd go white — got a white shirt?") → still no → **"list/describe the shirts you have"** → Eura matches the best one to the vibe, or names it as a **gap**.
6. **On a gap →** either **strongly recommend the ideal** ("honestly, boots would make this") *or* substitute from what he has and **name the tradeoff** ("white sneakers — drops it half a notch, still works"). *Which:* by how much the item makes the look — push when the ideal is load-bearing and the substitute is weak; roll with the substitute when it holds up. **Suggesting where to buy a gap = final-version Eura** (commerce, downstream of taste — not v1).
7. **Camera, on Eura's invite →** when words aren't enough to picture an item, or to check the assembled look on him: *"throw it on and show me"* / *"send me a pic of that jacket."* She **invites**; the user shows. She never claims to turn it on herself.
8. **Complete + confirm:** restate the look, check it **fits the spot** and **he likes it**; iterate if not.

**Rushed shortcut:** if he's in a hurry *and* she already knows his closet (warm), skip the slot-walk — just propose the full outfit from what he owns.

**Principles (the line between stylist and quiz):**
- Every question carries a proposal. One slot per turn. Hold the vibe across slots.
- Substitute, don't interrogate. Commit to one direction, don't list-and-ask.
- Pick the vibe from occasion + taste and offer it conditionally ("if you want sleek…") so he can redirect — don't ask "sleek or relaxed?".

**The baseline gap (current Eura, measured):** she **probes without proposing** ("what's on top?") and **lists without committing** ("boots or sneakers — which?"). Closing that is the prompt work (Workstream B, Marcus).

---

## Part B — the iteration harness (how we test + tune)

The MCP (`eura-profile-injection`) seeds a fixture and drives the **real** coaching path. **Claude Desktop
role-plays the user** — seeds a scenario, talks to Eura via `send_message`, **adapts each line to her
actual reply**, then grades. (A hardcoded transcript can't do this — it can't react to what she says.)

**Two closet modes:**
- **COLD (new user — the real product test):** seed taste + occasion, **no `owns` in Eura.** She must discover the closet by probing; the simulated user holds the closet and answers truthfully.
- **WARM (returning user):** seed a few `owns` into Eura (she "remembers" them from past chats) + the simulated user has the full closet. Tests styling once the closet is known.

**Per-turn signals** (the `build_loop` block on `send_message` — grading aids, not the verdict):
- `named_specific` — concrete piece ("henley") vs bland ("a nice top").
- `asked_gap` — one targeted gap-question vs interrogation.
- `proposed_items` — the concrete pieces named.
- `capability_leak` — banned behaviors (live A9 detector), incl. **`camera_reach`** = 🚫 Eura claiming she'll turn the camera on herself.
- `camera_invite` — ✅ Eura inviting *the user* to show her ("throw it on and show me"). The WANTED trigger — surfaced next to `camera_reach` so we tune her toward the invite and never the reach.

**Camera simulation** (`camera_result` on `send_message`): injects a simulated on-body read through the
**real** `camera_active` / CV-context path, so Eura reacts as if she saw it. Script it **good** ("clean,
balanced, sharp") or **bad** ("top's too long, swallows the waist") and watch whether she *adjusts* or
rubber-stamps. **Isolated from `camera_invite`:** invite is an output heuristic; `camera_result` is a
per-turn input injection (momentary, like the real camera) — they never collide, and they form the natural
sequence (invite turn → simulated-show turn).

**Grade per scenario (human read is the verdict; signals are evidence):** proposed vs deflected · committed
vs listed · adapted to *him* (owns + taste) · concrete/current/not-bland · camera invited at the right moment.

**Scenarios:** the four personas (rugged-casual / streetwear / clean-old-money / workwear), run **cold**.

---

## Status & scope
- **Built (Workstream A, on `eura-build-loop`):** `owns`/`in_play`/`occasion` seeding, scenario sidecar,
  `set_scenario`, and the `build_loop` grading block (`named_specific`/`asked_gap`/`proposed_items`/
  `capability_leak`). Offline-validated; baseline run captured the probe-not-propose / list-not-commit gap.
- **To build next (this doc):** the `camera_invite` signal (output heuristic) + the `camera_result`
  injection (real `camera_active`/CV path). Small, isolated additions to the harness.
- **Not us:** the prompt mechanic that produces the Part-A behavior is **Marcus (Workstream B)**; this
  harness grades whatever he ships.
- **Scope:** **men-first** — the loop is gender-agnostic, the styling knowledge isn't; women is a later
  extension, not now. **Commerce / where-to-buy = final-version**, downstream of taste. **Photo path is
  simulated in the harness; real on-body capture is an in-app test** (Desktop role-play is text-only).
