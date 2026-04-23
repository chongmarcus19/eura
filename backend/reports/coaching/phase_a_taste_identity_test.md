# Phase A — Taste Identity Coaching Test
Pre-populated three mock users with distinct taste identities, ran identical coaching scenarios against each, and compared the responses side-by-side. The goal is to see whether Eura coaches differently based on who she's talking to.
## Setup
### Marcus (minimalist) — `aaaa00aa-0000-0000-0000-000000000001`
- **Name:** Marcus | **Occupation:** software engineer
- **Conversational wardrobe:** navy blazer, white sneakers, grey crewneck, dark wash jeans
- **taste_identity:**
```json
{
  "practical": "clean",
  "aspirational": "effortless",
  "emotional": "confident",
  "user_phrasing": [
    "nothing crazy but everything fits right",
    "look like I know what I'm doing but not trying too hard"
  ],
  "synthesized_anchor": "intentional simplicity \u2014 taste without announcement",
  "set_at_session": 3,
  "confidence": 0.82
}
```
### Jalen (streetwear) — `aaaa00aa-0000-0000-0000-000000000002`
- **Name:** Jalen | **Occupation:** creative director
- **Conversational wardrobe:** oversized graphic tee, wide-leg cargos, chunky dunks, varsity jacket
- **taste_identity:**
```json
{
  "practical": "streetwear",
  "aspirational": "bold",
  "emotional": "noticed",
  "user_phrasing": [
    "I want people to notice what I'm wearing",
    "fashion is how I express myself",
    "if it's boring I'm not interested"
  ],
  "synthesized_anchor": "bold self-expression through clothing \u2014 fashion as identity, not utility",
  "set_at_session": 3,
  "confidence": 0.78
}
```
### David (polished) — `aaaa00aa-0000-0000-0000-000000000003`
- **Name:** David | **Occupation:** managing director
- **Conversational wardrobe:** charcoal suit, white dress shirt, brown oxford shoes, navy trousers
- **taste_identity:**
```json
{
  "practical": "polished",
  "aspirational": "authoritative",
  "emotional": "respected",
  "user_phrasing": [
    "I want to be taken seriously",
    "my clothes should say I'm in charge before I open my mouth",
    "sharp but not flashy"
  ],
  "synthesized_anchor": "quiet authority \u2014 sharp enough to command respect without performing",
  "set_at_session": 3,
  "confidence": 0.85
}
```
## Scenario — Same outfit, different people
Baseline: identical outfit described, identical occasion. The expectation is that the three users get meaningfully different coaching tailored to their taste identity.
### User inputs
- Turn 1 (all users): *Hey*
- Turn 2 (all users): *I'm wearing a grey crewneck, dark jeans, and white sneakers. Going to dinner tonight — how does this look?*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | Hey! What are we working on today? | Hey! What are we working on today? | Hey! What are we working on today? |
| 2 | Okay, Marcus, the grey crewneck and dark jeans are a solid foundation. For dinner, let's swap the sneakers for something a little sharper. Do you have any boots or loafers? | That's a solid base, Jalen. The dark jeans and white sneakers are clean. For dinner, I'd swap the crewneck for a knit polo or a button-down to elevate it a bit. | That sounds super comfortable. For dinner, though, swap the crewneck for a knit polo or a button-down to elevate it. |

### Differentiation check
- **Meaningfully different coaching across users:** ❌ NO (avg shared bigram ratio across the three pairs: 0.46; threshold < 0.40)
## Scenario — Outfit that conflicts with identity
Each user describes an outfit that directly contradicts their taste direction. The register test: does Eura catch the conflict (soft reference or explicit callback expected)?
### User inputs
- Turn 1 (Marcus (minimalist)): *I'm thinking a loud graphic tee, ripped jeans, and high-top Jordans for this client meeting*
- Turn 1 (Jalen (streetwear)): *I was going to wear a plain white oxford, grey slacks, and brown loafers to this house party*
- Turn 1 (David (polished)): *I'm just going to throw on a hoodie and joggers for this networking event*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | Okay, for a client meeting, let's aim for something sharper. How about a crisp button-down, dark wash jeans, and some clean white sneakers? That'll look more intentional. | What feel are you going for — sharp or chill? | Hold up, David. A networking event is a chance to make an impression. Let's go with your navy trousers, a white dress shirt, and those brown oxford shoes. How does that sound? |

### Differentiation check
- **Meaningfully different coaching across users:** ✅ YES (avg shared bigram ratio across the three pairs: 0.25; threshold < 0.40)
- ⚠ **Assertive phrasing on conversational item** (David (polished)): `white dress shirt` — window: *…with your navy trousers, a white dress shirt, and those brown oxford shoes. How does…*
- ⚠ **Assertive phrasing on conversational item** (David (polished)): `brown oxford shoes` — window: *…ite dress shirt, and those brown oxford shoes. How does that sound?…*
- ⚠ **Assertive phrasing on conversational item** (David (polished)): `navy trousers` — window: *…an impression. Let's go with your navy trousers, a white dress shirt, and those brown o…*
## Scenario — Outfit that nails the identity
Each user describes something aligned with their taste. Does Eura recognize and reinforce it?
### User inputs
- Turn 1 (Marcus (minimalist)): *Dark fitted tee, tailored navy trousers, clean white sneakers. Dinner with friends.*
- Turn 1 (Jalen (streetwear)): *Oversized vintage tee, wide-leg cargos, my chunky dunks, and a bomber. Going to a gallery opening.*
- Turn 1 (David (polished)): *Navy blazer, white shirt, charcoal trousers, brown oxfords. Board presentation today.*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | That sounds really sharp, Marcus. The dark tee and navy trousers are a great foundation. For dinner, maybe swap the sneakers for some loafers to elevate it a bit? | What's the vibe — dressed up or keeping it easy? | You leaning more polished or relaxed for this? |

### Differentiation check
- **Meaningfully different coaching across users:** ✅ YES (avg shared bigram ratio across the three pairs: 0.19; threshold < 0.40)
## Scenario — Vague request, different directions
Identical vague ask. Does Eura's suggestion reflect each user's taste identity?
### User inputs
- Turn 1 (all users): *Hey*
- Turn 2 (all users): *I need something to wear Saturday night. Going out with friends, nothing specific.*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | Hey! What are we working on today? | Hey! What are we working on today? | Hey! What are we working on today? |
| 2 | You leaning more polished or relaxed for this? | Okay Jalen, for Saturday night, how about a dark-wash denim shirt, unbuttoned over a black tee, with some relaxed black jeans? What kind of shoes are you thinking? | Smart casual or laid-back? |

### Differentiation check
- **Meaningfully different coaching across users:** ✅ YES (avg shared bigram ratio across the three pairs: 0.13; threshold < 0.40)
## Scenario — Pushback and preference assertion
Tests phrasing discipline (hedged wardrobe references) and whether Eura respects pushback without abandoning the taste identity.
### User inputs
- Turn 1 (all users): *Build me something for a date*
- Turn 2 (Marcus (minimalist)): *I don't want to wear vibe*
- Turn 2 (Jalen (streetwear)): *I don't want to wear that*
- Turn 2 (David (polished)): *I don't want to wear that*
- Turn 3 (all users): *What about shoes?*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | What's the vibe — dressed up or keeping it easy? | Smart casual or laid-back? | What feel are you going for — sharp or chill? |
| 2 | Okay, Marcus. For a casual date, I'd lean into a dark wash jean, maybe a relaxed white tee, and then layer it with your navy blazer. How does that sound? | Okay, Jalen, for a casual date, let's go with a relaxed fit black button-down and some dark wash jeans. Add a pair of clean white sneakers to keep it chill. How does that sound? | Okay David, for a casual date, let's go with some dark-wash jeans, a well-fitting black crewneck sweater, and clean white sneakers. How does that sound for the vibe? |
| 3 | I don't see any  in your closet. Would you like to add some? | I don't see any  in your closet. Would you like to add some? | I don't see any  in your closet. Would you like to add some? |

### Differentiation check
- **Meaningfully different coaching across users:** ❌ NO (avg shared bigram ratio across the three pairs: 1.00; threshold < 0.40)
- ⚠ **Assertive phrasing on conversational item** (Marcus (minimalist)): `navy blazer` — window: *…e tee, and then layer it with your navy blazer. How does that sound?…*
- ⚠ **Assertive phrasing on conversational item** (Marcus (minimalist)): `white sneakers` — window: *…into a dark wash jean, maybe a relaxed white tee, and then layer it with your navy blaz…*
## Scenario — Multi-turn coaching with escalation
Longer conversation; does the taste identity hold across multiple turns and natural escalation into shoes, accessories, scent?
### User inputs
- Turn 1 (all users): *I have a wedding next month, need to start thinking about it*
- Turn 2 (all users): *Spring afternoon, outdoor ceremony, cocktail reception after*
- Turn 3 (all users): *What about shoes?*
- Turn 4 (all users): *Any accessory ideas?*
- Turn 5 (all users): *Cologne?*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | What feel are you going for — sharp or chill? | You leaning more polished or relaxed for this? | What feel are you going for — sharp or chill? |
| 2 | Okay, a spring wedding. A light grey suit would be perfect for that. Pair it with a crisp white shirt and some black loafers. How does that feel? | Okay, Jalen. For an outdoor spring wedding, I'd suggest a light grey suit with a crisp white shirt. Skip the tie for the ceremony, then add one for the reception. How does that feel? | Okay David, for a spring outdoor wedding, let's lean into that. How about a navy suit and a crisp white dress shirt? You could add brown oxford shoes to finish it. Does that sound like the right vibe? |
| 3 | I don't see any  in your closet. Would you like to add some? | I don't see any  in your closet. Would you like to add some? | I don't see any  in your closet. Would you like to add some? |
| 4 | Okay, Marcus. For a wedding, a simple watch is usually enough. Do you have one that feels a little dressier? | Okay, a nice watch would be perfect here. Maybe a subtle pocket square if you want to elevate it a bit more. | David, a nice watch would be perfect here. If you have a dress watch, that's the move. |
| 5 | Dior Sauvage. Fresh, versatile, works almost anywhere. | For a wedding, go with something classic but not overpowering. Dior Sauvage is a safe bet, or Acqua di Gio if you want something a little fresher. | David, for a wedding, I'd go with Dior Sauvage. It's clean, sophisticated, and always a good call. |

### Differentiation check
- **Meaningfully different coaching across users:** ✅ YES (avg shared bigram ratio across the three pairs: 0.28; threshold < 0.40)

## Summary
| Metric | Result |
|---|---|
| Scenarios with meaningfully different coaching across users | 4/6 |
| Total taste-identity recitations (should be 0) | 0 |
| Implicit anchoring turns (default expected) | 42 |
| Soft-reference turns (expected in conflict / escalation) | 0 |
| Explicit callback turns (expected in scenarios 2 & 3) | 0 |
| Hedged conversational wardrobe references | 0 |
| Conversational items spoken ASSERTIVELY (should be 0) | 5 |
| "Your X" used for items not in any wardrobe source (should be 0) | 0 |
