# Eura: Strategy & Priorities for April 2026 Launch

**Date:** February 26, 2026
**Target TestFlight Date:** April 10-20, 2026

---

## The Vision: Taste Engine, Not Closet App

Eura is not a fashion/closet organizer. It's a **style and taste engine**.

Fashion is about *feel* — style is holistic. It's clothes + haircut + facial hair + accessories. Eura should understand taste as a whole, not just manage a wardrobe. The framing is **"complete the look"** — starting from an outfit and extending outward across categories.

### The Taste Loop

1. **Learn** — Eura observes your choices, swipes, outfits, what you keep coming back to
2. **Express** — helps you articulate and execute on that taste ("complete the look")
3. **Challenge** — through the Mart, introduces things that stretch your taste graph without breaking it (e.g., "you always gravitate toward X, but here's Y that shares the same underlying DNA")
4. **Learn again** — your reactions to those challenges refine the model further

The Mart is the mechanism for taste *expansion*, not just a marketplace. It's where Eura introduces controlled friction against your comfort zone.

This is a **north star** we build toward incrementally — not a rewrite.

### "Complete the Look" — Incremental Levels

| Level | What It Does | When |
|-------|-------------|------|
| Basic | Category gap-filling ("you're missing shoes, here are some from your closet") | Pre-TestFlight |
| Smarter | Taste-aware suggestions ("based on the vibe of this outfit, *these* shoes") | Post-TestFlight |
| Expansive | Cross-category ("this look would work with this type of hairstyle / this accessory") | Later |
| Generative | Eura proactively suggests complete looks based on context (weather, event, mood) | North star |

The Mart plugs in at every level. At level 1: "you don't own shoes that work, here's some." At level 3: "you've never tried this kind of accessory but it fits your taste DNA."

---

## Why April 10-20 Instead of March 30

Shipping something forgettable on March 30 vs. shipping something that makes testers say "this feels different" in mid-April — that's worth the extra 2-3 weeks. TestFlight is the first impression with real users.

The extra time buys us:
- Infrastructure/security work that prevents embarrassing failures
- Making the core flows feel agentic and smooth instead of generic
- A more defensible product that testers compare to a taste engine, not every other closet app

**The constraint:** these extra weeks have a concrete scope tied to them (listed below). This is not open-ended polish.

---

## Priority Stack

### Tier 1: Launch Safely (MUST complete before TestFlight)

Everything in the [Pre-Launch Audit](../PRE_LAUNCH_AUDIT.md). The audit found **13 launch-blocking issues** and **23 high-priority issues**. Some were fixed in commit `c5f9234`, but remaining work includes:

- Prompt injection sanitization across 9+ LLM call sites
- Schema drift / migration issues (crashes on fresh deployment)
- Silent AI failures returning HTTP 200 OK
- Remaining IDOR and auth gaps
- Dependency CVE (python-jose)
- Connection pooling, unbounded caches (MiraController cache, memory exhaustion)
- Rate limiting on expensive endpoints (visualization, AI calls)
- Error handling on DB calls in auth routes
- Startup validation for required API keys

**None of the smart features matter if data leaks or things crash.**

### Tier 2: Make Eura Smarter & More Agentic

This is where the taste engine vision becomes real for testers. Priority order:

#### 1. Persistent User Memory (Phase 2 from Agentic Roadmap)
**Why:** The single biggest shift in perceived intelligence. An agent that forgets you every 15 minutes isn't an agent. Memory alone makes Eura feel like she *knows* you.
- User preferences, events, feedback patterns persist across sessions
- Eura recalls context: "you mentioned a wedding in April," "you prefer fitted silhouettes"
- See [Agentic Roadmap Phase 2](EURA_AGENTIC_ROADMAP.md) for schema and implementation details

#### 2. Complete the Action Space (Phase 1 TODOs)
**Why:** When a user says "remove my blue jacket" and it hits a dead end, the illusion breaks. Completing these is small effort, big impact.
- Closet search by name (fuzzy matching)
- Closet item removal with confirmation
- Item info retrieval (semantic data, wear count, compatible items)

#### 3. Sharper Fashion Analysis
**Why:** If Eura's outfit ratings and suggestions are inconsistent or generic, she doesn't feel like she has taste.
- Tighten analysis prompts for more consistent, opinionated scoring
- Better gap detection in wardrobe insights
- More intelligent outfit generation (coherent styling, not just compatible items)

#### 4. Visualization: Switch to Collage (for now)
**Why:** The current Gemini mannequin visualization is nondeterministic — sometimes decent, sometimes obviously wrong. Inconsistent output actively hurts trust in Eura. A user sees one bad visualization and questions everything.

**Decision:** Default to a clean flat-lay collage layout for TestFlight.
- Deterministic — same items, same output, every time
- Fast — no 10-30 second API call
- Shows the *real* items, not a model's interpretation
- Flat-lay layouts are used by high-end styling apps and real stylists

Keep Gemini visualization as an optional/experimental "preview on mannequin" behind a tap. Post-TestFlight, real user feedback will tell us whether people want mannequin visualization, collage, or something else — and we invest in the right direction then.

### Tier 3: Nice-to-Have (if time allows before TestFlight)

#### Automated Closet Mode
Eura uses camera frames and asks: "Want me to add this to your closet?" This is one of the most *visibly* agentic features because Eura initiates — she sees something and acts. But it's a new interaction pattern that needs to feel right, not rushed.

#### Styling Beyond Fashion
Haircut/accessory suggestions in "complete the look." Can start as text suggestions without needing a new data pipeline. Grounded in a specific outfit moment ("this look would extend well with...") rather than being abstract.

### What We're NOT Doing Before TestFlight

- **Phase 3: Function calling refactor** — the right architecture long-term, but a big rewrite. The current intent routing works. Make it work *better* with improved prompts and memory rather than replacing the plumbing before TestFlight. Do this post-TestFlight when we have real user feedback on *what* Eura should do, then rebuild *how* she does it.
- **Phase 4-5: Proactive suggestions, weather/calendar** — depends on memory + function calling being in place.
- **Avatar-based virtual try-on** — post-TestFlight. Collage is the right call for now.

---

## What "Agentic" Means Concretely

Making Eura feel agentic isn't one feature — it's layered across the work:

| What | Why It's Agentic |
|------|-----------------|
| Stability (Tier 1) | An agent that crashes isn't an agent |
| Persistent memory | She *knows* you across sessions |
| Complete action space | She can *do* what you ask without dead ends |
| Sharper analysis | She has *taste* — opinionated, consistent, smart |
| Automated closet mode | She *initiates* — sees something and acts |
| Function calling (post-TF) | She *reasons* — chains actions for compound requests |

For mid-April, we get the first four. That's enough to make testers feel like they're talking to a stylist, not a chatbot.

---

## Reference Documents

- [Pre-Launch Audit](../PRE_LAUNCH_AUDIT.md) — full security/infrastructure findings
- [Agentic Roadmap](EURA_AGENTIC_ROADMAP.md) — 5-phase technical roadmap for agentic architecture
