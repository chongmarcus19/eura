# Eura: Interaction Modes Roadmap

**Date:** March 5, 2026
**Status:** Pre-development — for cofounder alignment

---

## Overview

Eura currently operates as a voice-first assistant with a live camera feed. We're expanding into three distinct interaction modes so users can engage with Eura however feels natural in the moment — hands-free while getting dressed, quick photo snaps on the go, or silent texting on the subway.

All three modes share the same backend brain (MiraController, closet, generation, memory). The difference is the **input/output channel**, not the intelligence.

### The Three Modes

| Mode | Input | Output | Camera | Voice | Who Initiates Saves |
|------|-------|--------|--------|-------|-------------------|
| **User Mode** (default) | Voice + manual photos | Voice + visuals | Live (Eura can see) | Yes | User takes/selects photos |
| **Auto Mode** | Voice + Eura captures frames | Voice + visuals | Live (Eura can see) | Yes | Eura suggests saves, user approves |
| **Text Mode** | Typed messages + uploaded images | Text + images | No | No | User uploads manually |

**Key distinction:** User Mode and Auto Mode both have live camera — Eura can always see what you're wearing and answer "how does this look?" The only difference is who initiates saving items. Text Mode is the camera-off, silent alternative.

---

## Mode 1: Text Mode (Build First)

### Why First
- No camera or voice dependencies — fully testable without a physical device
- Forces us to define the complete action set as explicit UI affordances (upload, reference, generate, etc.)
- Patterns built here (message rendering, image carousels, action buttons) reuse in all modes
- Lowest technical risk, highest clarity on what Eura "can do"

### What It Is
A chat interface — like iMessage with a fashion AI. User types, Eura responds with text and images. Users can attach photos to upload items or add references.

### UX Flow
```
┌─────────────────────────────────┐
│  Eura Chat                  ··· │
├─────────────────────────────────┤
│                                 │
│  [User] What should I wear to   │
│         dinner tonight?         │
│                                 │
│  [Eura] Based on your closet,   │
│  here are 3 options:            │
│  ┌─────┐ ┌─────┐ ┌─────┐      │
│  │ Opt1│ │ Opt2│ │ Opt3│      │
│  └─────┘ └─────┘ └─────┘      │
│  [Save] [Refine] [Rate]        │
│                                 │
│  [User] 📎 [photo attached]    │
│         Add this to my closet   │
│                                 │
│  [Eura] Got it — navy blazer    │
│  added to your closet. It pairs │
│  well with 4 items you own.     │
│                                 │
├─────────────────────────────────┤
│  [📎] Type a message...  [Send] │
└─────────────────────────────────┘
```

### User Actions via Text
| Action | How | Example |
|--------|-----|---------|
| Generate outfit | Type request | "What should I wear tomorrow?" |
| Rate outfit | Attach photo | "How does this look?" + photo |
| Add to closet | Attach photo + say so | "Add this to my closet" + photo |
| Add reference | Attach photo + say so | "Use this as inspo" + photo |
| Search closet | Type query | "Show me my blue jackets" |
| Wardrobe insights | Type query | "What gaps do I have?" |
| Browse Mart | Type query | "Find me white sneakers under $150" |

### Technical Scope

**Frontend:**
- New `TextModeScreen` with chat UI (message list, input bar, image attachment)
- Message bubbles: text, image carousel, outfit cards, action buttons
- Image picker for attaching photos (camera roll or take photo)
- Conversation history (scrollable, persisted)

**Backend:**
- Existing `POST /conversation/{id}/message` endpoint already handles text
- Need to support image attachments in conversation messages
- Response format needs to include structured blocks (text, images, action buttons)
- No new AI logic — same MiraController handlers, just text I/O instead of voice

**What We Reuse:**
- All existing generation, rating, closet, mart endpoints
- Conversation model and history
- MiraController intent classification (already text-based under the hood)

### Estimated Scope
- Frontend: Chat UI, message rendering, image attachment — **5-7 days**
- Backend: Image-in-conversation support, structured response blocks — **2-3 days**
- Polish: Loading states, error handling, keyboard behavior — **2 days**

---

## Mode 2: Mart Brand Preferences (Build Second)

### Why Second
- Pure backend + simple UI — no camera or device dependency
- Directly enhances the product story ("Eura knows your taste *and* your trusted brands")
- Feeds into all three modes (text, user, auto) when suggesting purchases

### What It Is
Users set their favorite brands. When Eura finds wardrobe gaps or suggests Mart items, she biases toward brands the user already likes and trusts.

### UX Flow
```
┌─────────────────────────────────┐
│  My Brands                  Edit│
├─────────────────────────────────┤
│                                 │
│  ┌──────┐ ┌──────┐ ┌──────┐   │
│  │ Nike │ │Zara  │ │ COS  │   │
│  └──────┘ └──────┘ └──────┘   │
│  ┌──────┐ ┌──────┐            │
│  │Uniqlo│ │ Aime │            │
│  └──────┘ └──────┘            │
│                                 │
│  [+ Add Brand]                  │
│                                 │
│  ── How Eura uses this ──       │
│  When finding items to fill     │
│  wardrobe gaps, Eura will       │
│  prioritize these brands first. │
│                                 │
└─────────────────────────────────┘
```

### Technical Scope

**Database:**
```sql
CREATE TABLE user_brand_preferences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    brand_name VARCHAR(100) NOT NULL,
    priority INT DEFAULT 1,        -- higher = stronger preference
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(user_id, brand_name)
);
```

**Backend:**
- CRUD endpoints: `GET/POST/DELETE /user/brands`
- Inject brand preferences into Mart search/gap-fill queries
- Weight Mart results toward preferred brands (boost score, not hard filter)

**Frontend:**
- Brand picker UI (search + chips) in Profile or Mart settings
- Optional: add during onboarding ("What brands do you like?")

### Estimated Scope
- Backend: Migration, CRUD, search biasing — **2-3 days**
- Frontend: Brand picker, profile integration — **2-3 days**

---

## Mode 3: User Mode Refinement (Build Third)

### Why Third
- This is mostly what we have today — needs refinement, not a rebuild
- Requires iOS device for camera testing

### What Changes From Current
The current LiveKit voice mode *is* User Mode. What's missing:

1. **Photo carousel** — when user takes a photo, it appears in a horizontal strip. User can tap to select which photos to act on.
2. **Destination picker** — after taking/selecting a photo, two clear options: **"Add to Closet"** or **"Show Eura"** (ephemeral context). After "Show Eura", an optional "Save to Taste Profile" button appears.
3. **Eura can always see** — confirm that current frame capture is working and Eura can answer "how does this look?" at any time without the user explicitly taking a photo.

### UX Flow
```
┌─────────────────────────────────┐
│  [Camera Feed — Eura can see]   │
│                                 │
│                                 │
│                                 │
├─────────────────────────────────┤
│  Photos: [img1] [img2] [img3]  │
│          ↑ selected             │
│                                 │
│  [Add to Closet] [Show Eura]   │
│  [🎤 Speaking to Eura...]      │
└─────────────────────────────────┘
```

### Technical Scope
- Photo carousel component (reuse from Text Mode image handling)
- Destination picker (closet vs show Eura), shared between voice and text modes
- "Save to Taste Profile" action after showing Eura
- Verify frame capture works for real-time "how do I look?" questions
- **3-5 days** with iOS testing

---

## Phase 4: Auto Capture Toggle (Build Last)

### Why Last
- Highest complexity — proactive frame analysis, smart capture timing, approval UX
- Depends on User Mode being solid (carousel, save flow)
- Needs real-world testing to tune "when should Eura capture?"

### What It Is
A toggle within User Mode. When enabled, Eura proactively captures frames when she detects something worth saving. She asks: "That jacket looks new — want me to add it to your closet?" User approves or dismisses. **Everything else about User Mode still works** — user can still manually take photos, talk to Eura, browse carousel, etc.

### Key Design Questions (To Resolve)
1. **Capture trigger:** How does Eura decide when to capture? Timer-based? Outfit change detection? User stands still for 3 seconds?
2. **Approval UX:** Toast notification? Voice prompt? Both?
3. **Frequency:** How often should Eura suggest? Too much = annoying. Too little = pointless.
4. **Privacy:** Clear indicator that auto capture is on. Easy toggle off.

### Technical Scope
- Frame analysis pipeline (periodic frame → diff detection → capture decision)
- Approval flow (notification + voice prompt + undo)
- Auto capture toggle in camera UI (pill/icon)
- Tuning capture frequency and triggers
- **1-2 weeks** including real-world testing and tuning

---

## Build Order Summary

```
Phase 1: Text Mode          ← No device needed, defines the action set
    ↓
Phase 2: Mart Brands        ← Backend + simple UI, enhances all modes
    ↓
Phase 3: User Mode Polish   ← Refine existing camera mode, needs iOS
    ↓
Phase 4: Auto Mode          ← Builds on User Mode, needs tuning
```

### Dependencies
- Text Mode has **zero dependencies** — can start immediately
- Mart Brands has **zero dependencies** — can be built in parallel with Text Mode
- User Mode Polish depends on having a Mac/iOS device for testing
- Auto Mode depends on User Mode being solid (carousel, save flow)

### What's Shared Across Modes
| Component | Used By |
|-----------|---------|
| MiraController (intent + handlers) | All modes |
| Closet CRUD + generation + rating | All modes |
| Conversation model + history | Text + User + Auto |
| Image attachment handling | Text + User + Auto |
| Photo carousel component | Text + User + Auto |
| Brand preference biasing | All modes (via Mart) |
| Frame capture + analysis | User + Auto only |
| Voice I/O (LiveKit) | User + Auto only |

---

## Design Decisions (Resolved)

### Auto Mode is a toggle, not a separate mode

Auto Mode is **not** a standalone mode — it's a toggle on top of User Mode. User Mode is always the base. When Auto capture is on, Eura proactively captures frames, but the user can still manually take photos, talk to Eura, and do everything User Mode offers.

This means there are really only **two modes**:

| | Camera/Voice | Text |
|---|---|---|
| Auto capture OFF | **User Mode** (default) | **Text Mode** |
| Auto capture ON | **User Mode + Auto** | Text Mode |

### Sidebar & navigation

The sidebar entry is **"Eura"** (not "Eura Live" or separate entries). Text Mode and Voice/Camera Mode live under this single entry. There is no separate "Text Mode" item in the sidebar — it's a toggle within the Eura screen.

### Mode switching — Voice/Text toggle in header

```
┌──────────────────────────────────────┐
│  ☰   [🎤│💬]   Eura   [Auto] [+]   │
└──────────────────────────────────────┘
```

- **Voice/Text toggle** `[🎤│💬]` sits in the header bar. Tapping switches between voice+camera and text chat. Feels like toggling camera on/off.
- **Auto capture toggle** `[Auto]` only appears when in voice/camera mode. Simple on/off pill.
- The toggle is always visible and easy to reach — no buried settings or mode picker screens.

### Photo destination picker — 2 options

When a user attaches or captures a photo (in either mode), they choose from **two destinations**:

1. **Add to Closet** — processes the item (segmentation, embedding, categorization) and saves it to the user's closet. Primary action.
2. **Show Eura** — sends the photo as ephemeral context for the current conversation. Eura can see it, comment on it, use it for outfit suggestions, but it's not automatically saved anywhere.

After "Show Eura", the user can optionally tap **"Save to Taste Profile"** if they want Eura to remember it as a style reference. This is an explicit, user-initiated action.

**What we removed:** A separate "Add as Reference" destination. Instead, reference images flow through "Show Eura" → optional save to Taste Profile.

### Implicit taste learning

Eura learns the user's taste **implicitly** from all conversations — like Spotify learning music taste from listening history. Every outfit rating, generation request, and feedback subtly updates Eura's understanding of what the user likes.

However, Eura does **not** auto-save images to the Taste Profile. Saving to Taste Profile is always an explicit user action ("Save to Taste Profile" button). This keeps the user in control of their curated taste references while Eura still learns passively from interactions.

### Conversation continuity

Yes — conversations carry over between modes. When switching, Eura has short-term context of what was discussed so she can pick up naturally. ("We were just talking about your dinner outfit — here are those 3 options as images.")

### Push notifications

Yes. Eura can proactively reach out via push notifications with text-mode style messages for re-engagement. Examples:
- "You added 3 new items this week — want to see what outfits I can make?"
- "It's going to be cold tomorrow — here's a look that works"

Notification taps open into the relevant mode (text or voice depending on content/user preference).

### Onboarding

New users start in **User Mode** (voice + camera) — it's the most impressive first impression. Text Mode is always one tap away for users who prefer it.

---

## Open Questions

1. **Auto capture tuning** — What triggers Eura to capture? Timer? Outfit change detection? Stillness? Needs real-world testing.
2. **Notification frequency** — How often is too often? Need a cadence that feels helpful, not spammy.
3. **Base64 → multipart** — Image attachments currently send inline base64. Need to migrate to multipart upload for performance (especially large images).

---

*This roadmap builds on the existing architecture. All modes share the same AI backend — we're adding new input/output channels, not rebuilding intelligence.*
