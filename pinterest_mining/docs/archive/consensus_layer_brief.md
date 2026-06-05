# Consensus WHAT-Layer — plain-English brief

> A no-jargon orientation to the consensus layer: what it is, how we got here, and where it stands.
> Companion to the build spec of record: `EURA_CONSENSUS_WHAT_LAYER_v2_buildspec.md` (currently v2.1.1).
> Written to re-orient yourself first; shareable with Marcus.

## What this is

An internal **cheat-sheet for Eura** of *what men commonly wear together* — scoped by style + season +
the item in play. It grounds the coaching model (Haiku 4.5) so she assembles real, taste-relative
outfits in the moment instead of guessing.

- It's the **floor** (common knowledge), never the **moat** (the user's personal taste / Taste Ledger).
- It's **internal** — Eura uses it to think; she never reads it aloud.

## The one idea to remember: "marginals"

A **marginal** is just *a count of how often things show up together, with no claim about why.*

> men · streetwear · with shorts → footwear: white sneaker (usually) · socks: white crew sock (usually)

That's the whole unit. "When guys wear streetwear shorts, here's what's usually on their feet." It's
useful because that's exactly the raw material a stylist needs — Eura can lean into the common move or
deliberately go against it. We deliberately **don't** try to explain *why* ("socks make legs look
longer") — a cheap model gets the "why" confidently wrong, and you can't prove it from photos anyway.
Counting, you can prove. The "why" gets generated live, by the coaching model, not baked in.

## How we got here (all design + one experiment — no production code yet)

1. **Started with "drivers"** — trying to figure out what *causes* a styling choice. The first real mine
   proved that doesn't work at our data scale: you get statistical artifacts, not insight.
2. **Pivoted to marginals** — just count what co-occurs. Reliable, and it's what a stylist actually needs.
3. **Hit the core problem:** you can't trust a Pinterest *search term* to label a photo's style —
   searching "streetwear trousers" drags in old-money and tailored looks.
4. **Validated the fix:** let the AI label each photo *by looking at it*, not by the search term. Tested
   on 28 photos → it correctly caught **all 8** that the search had mislabeled. That experiment is the
   green light for the whole approach.

## What the v2 spec actually says to build

- **Mine wide, label by looking** — broad searches build a photo pool; the AI assigns each photo's style
  from the image, not the query.
- **Group styles into clusters** (street / clean-tailored / smart / …) — fine labels blur, clusters
  separate cleanly.
- **Season, not occasion**, as the offline scope; occasion is handled live in conversation.
- **Count → hedge** ("usually / often / sometimes") with honest statistics; never overclaim.
- **One photo pool feeds every lookup** — the efficient part; beats Pinterest's rate-limiting.
- **Serve it as a simple lookup**; the coaching model does all outfit assembly live.
- **Two safety gates before anything reaches a user:** (a) prove the AI's photo-labeling is accurate on
  the *hard* cases; (b) prove near-duplicate photos get collapsed (the counts are the whole confidence
  signal).
- **Hard rule: the user's taste always beats the consensus.**
- **Integration:** a parallel channel next to `brand_graph`; Marcus owns the prompt wiring; no controller
  or database changes.

## Where it stands

- The design is **build-ready** and has survived **two independent outside reviews** (Claude Desktop).
- **Nothing is built yet** — it's all spec plus that one validation experiment.
- **Agreed next step: derisk first.** Run the accuracy check on the AI's photo-labeling. If it passes →
  start building. If not → fix the labeling before building anything.

## The honest caveat

We've proven the idea is *sound and plausible*. We have **not** yet proven it makes Eura's styling
*better* — that real A/B test is still ahead. Everything so far is "inducible and plausible," not "helps."
