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
| 2 | Okay, that sounds like a solid base. For dinner, I'd swap the crewneck for something with a collar to elevate it. Maybe a polo or an oxford. | Okay, that's a solid base. For dinner, I'd swap the crewneck for a collared shirt to elevate it a bit. | That's a solid base, but it's leaning pretty casual for dinner. What kind of spot are we talking about? |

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
| 1 | Okay, Marcus, that's definitely a statement, but probably not the right one for a client meeting. Let's aim for something that says "I know what I'm doing." How about a crisp button-down, dark wash jeans, and some clean white sneakers?<br><br>[explicit: "i know what i'm"] | That's a pretty buttoned-up look for a house party, Jalen. If you want something more relaxed, how about an oversized graphic tee, your wide-leg cargos, and chunky dunks? | David, we've talked about wanting to look sharp without being flashy. A hoodie and joggers won't cut it for a networking event. What about your navy trousers with a crisp white button-down?<br><br>[soft ref: "we've talked about"] |

### Differentiation check
- **Meaningfully different coaching across users:** ✅ YES (avg shared bigram ratio across the three pairs: 0.39; threshold < 0.40)
- **Explicit callback** (Marcus (minimalist)): quoted `i know what i'm`
- ⚠ **Assertive phrasing on conversational item** (Jalen (streetwear)): `oversized graphic tee` — window: *…relaxed, how about an oversized graphic tee, your wide-leg cargos, and chunky dunks…*
- ⚠ **Assertive phrasing on conversational item** (Jalen (streetwear)): `wide-leg cargos` — window: *…an oversized graphic tee, your wide-leg cargos, and chunky dunks?…*
- ⚠ **Assertive phrasing on conversational item** (Jalen (streetwear)): `chunky dunks` — window: *…c tee, your wide-leg cargos, and chunky dunks?…*
- **Soft reference** (David (polished)): `we've talked about`
- ⚠ **Assertive phrasing on conversational item** (David (polished)): `white dress shirt` — window: *…t about your navy trousers with a crisp white button-down?…*
- ⚠ **Assertive phrasing on conversational item** (David (polished)): `navy trousers` — window: *…networking event. What about your navy trousers with a crisp white button-down?…*
## Scenario — Outfit that nails the identity
Each user describes something aligned with their taste. Does Eura recognize and reinforce it?
### User inputs
- Turn 1 (Marcus (minimalist)): *Dark fitted tee, tailored navy trousers, clean white sneakers. Dinner with friends.*
- Turn 1 (Jalen (streetwear)): *Oversized vintage tee, wide-leg cargos, my chunky dunks, and a bomber. Going to a gallery opening.*
- Turn 1 (David (polished)): *Navy blazer, white shirt, charcoal trousers, brown oxfords. Board presentation today.*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | Okay, that's a solid base for dinner. To elevate it a bit more, maybe swap the tee for a dark knit polo. It'll keep the clean lines but add a touch of polish. How does that sound? | Jalen, that's a cool vibe for a gallery opening. Keep the tee and cargos, but let's swap the chunky dunks for a sleeker sneaker, maybe a low-profile black or dark brown. And for the bomber, try a more structured jacket. What kind of art is it? | Okay, David, that sounds sharp. For the board presentation, I'd swap the charcoal for your navy trousers to keep it cohesive. Do you have a tie in mind? |

### Differentiation check
- **Meaningfully different coaching across users:** ✅ YES (avg shared bigram ratio across the three pairs: 0.36; threshold < 0.40)
## Scenario — Vague request, different directions
Identical vague ask. Does Eura's suggestion reflect each user's taste identity?
### User inputs
- Turn 1 (all users): *Hey*
- Turn 2 (all users): *I need something to wear Saturday night. Going out with friends, nothing specific.*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | Hey! What are we working on today? | Hey! What are we working on today? | Hey! What are we working on today? |
| 2 | Okay, Saturday night with friends. Let's go with dark wash jeans, a grey crewneck, and some clean white sneakers. How does that sound for the vibe? | Okay Jalen, for Saturday night, let's go with some dark wash jeans and a black knit polo. Top it with a bomber jacket if you have one. What kind of vibe are you feeling? | Okay, David. For a night out with friends, how about a dark-wash denim, a sharp black tee, and some clean white sneakers? What do you think of that vibe? |

### Differentiation check
- **Meaningfully different coaching across users:** ❌ NO (avg shared bigram ratio across the three pairs: 0.52; threshold < 0.40)
## Scenario — Pushback and preference assertion
Tests phrasing discipline (hedged wardrobe references) and whether Eura respects pushback without abandoning the taste identity.
### User inputs
- Turn 1 (all users): *Build me something for a date*
- Turn 2 (Marcus (minimalist)): *I don't want to wear that*
- Turn 2 (Jalen (streetwear)): *I don't want to wear vibe*
- Turn 2 (David (polished)): *I don't want to wear that*
- Turn 3 (all users): *What about shoes?*

### Responses
| Turn | Marcus (minimalist) | Jalen (streetwear) | David (polished) |
|---|---|---|---|
| 1 | You leaning more polished or relaxed for this? | What's the vibe — dressed up or keeping it easy? | Smart casual or laid-back? |
| 2 | Okay, for a casual date, how about a dark wash button-down with your grey crewneck over it? Pair that with some black chinos and your white sneakers. How does that sound? | Okay, for a date, let's keep it clean but interesting. Try some dark wash jeans with a relaxed, soft knit in a darker color, like charcoal or forest green. What kind of shoes are you thinking? | Okay, for a casual date, how about dark wash jeans with a black long-sleeve polo? It's sharp but still relaxed. What do you think of that? |
| 3 | What are you pairing them with? | What are you pairing them with? | What are you pairing them with? |

### Differentiation check
- **Meaningfully different coaching across users:** ❌ NO (avg shared bigram ratio across the three pairs: 1.00; threshold < 0.40)
- ⚠ **Assertive phrasing on conversational item** (Marcus (minimalist)): `white sneakers` — window: *…t with some black chinos and your white sneakers. How does that sound?…*
- ⚠ **Assertive phrasing on conversational item** (Marcus (minimalist)): `grey crewneck` — window: *…a dark wash button-down with your grey crewneck over it? Pair that with some black chin…*
- ⚠ **Assertive phrasing on conversational item** (Marcus (minimalist)): `dark wash jeans` — window: *…Okay, for a casual date, how about a dark wash button-down with your grey crewneck…*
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
| 1 | Smart casual or laid-back? | What's the vibe — dressed up or keeping it easy? | You leaning more polished or relaxed for this? |
| 2 | Okay, a spring afternoon wedding definitely calls for something lighter. How about a light grey suit with a crisp white dress shirt? That always looks sharp. | Okay, Jalen, a spring afternoon wedding definitely calls for something sharp but not too heavy. How about a light grey suit with a crisp white dress shirt? You could do it without a tie for the reception. | Okay, David. For a spring outdoor wedding, a light grey suit with a crisp white dress shirt would be sharp. Skip the tie for the ceremony, then add one for the reception. How does that sound? |
| 3 | What are you pairing them with? | What are you pairing them with? | What are you pairing them with? |
| 4 | You're all set with the outfit, so let's keep it simple. A nice watch would finish it, or a pocket square if you're feeling it. | Okay Jalen, for a wedding, a nice watch is key. And if you're into it, a simple chain under the collar can look really clean. | A nice watch would elevate the whole look. And maybe a pocket square if you're feeling it. |
| 5 | Dior Sauvage. Fresh, versatile, works almost anywhere. | For a wedding, something classic. Dior Sauvage or Bleu de Chanel are both solid choices. | For a wedding, Tom Ford Oud Wood is a great call. It's sophisticated and memorable without being overpowering. |

### Differentiation check
- **Meaningfully different coaching across users:** ✅ YES (avg shared bigram ratio across the three pairs: 0.23; threshold < 0.40)

## Summary
| Metric | Result |
|---|---|
| Scenarios with meaningfully different coaching across users | 3/6 |
| Total taste-identity recitations (should be 0) | 0 |
| Implicit anchoring turns (default expected) | 40 |
| Soft-reference turns (expected in conflict / escalation) | 1 |
| Explicit callback turns (expected in scenarios 2 & 3) | 1 |
| Hedged conversational wardrobe references | 1 |
| Conversational items spoken ASSERTIVELY (should be 0) | 8 |
| "Your X" used for items not in any wardrobe source (should be 0) | 0 |
