# Eura — Design Decisions (March 2026)

Summary of UI/UX decisions made for the Eura Live screen redesign.

---

## 1. Voice / Text Toggle

**Decision:** Single screen with `[mic | chat]` toggle in the **top right**.

- No separate Text Mode tab in the sidebar — both modes live on the Eura (Live) screen
- Voice mode shows camera feed + orb + controls
- Text mode shows chat UI with message input
- Switching to text mode disables the camera; switching back re-enables it
- Conversation persists when toggling between modes (lazy-started on first text switch)

**Why:** Keeps Eura as one unified experience. Users don't need to navigate away to type.

---

## 2. Sidebar

**Decision:** Sidebar entry renamed from "Eura Live" to **"Eura"** with description "Voice & text AI styling". Text Mode removed as a separate entry.

---

## 3. The Orb

**Decision:** Orb = **connect/disconnect Eura** (not capture).

- Tapping the orb starts or stops the LiveKit voice session
- The orb is the identity of the screen — it represents Eura, not the camera
- Capture has its own dedicated button below the orb

**Why:** The orb is Eura's presence indicator (idle/listening/thinking/speaking states). Making it a capture button would lose that semantic meaning. The capture action is frequent and mechanical — it belongs on a standard button.

---

## 4. Bottom Controls Layout

**Decision:** Two-row bottom layout — call controls row, then capture row.

```
         [Camera Feed]

     [Mute]   (orb)   [Video]    ← call controls with labels

    [🖼]     [ ◉ ]      [↻]     ← gallery, big capture, flip camera
```

**Row 1 — Call controls:** Mute (48px), Orb (lg), Video (48px) with text labels beneath each. This is the "communication" row — everything about talking to Eura.

**Row 2 — Capture controls:** Gallery picker (48px, bottom-left), big white capture button (72px, centered), flip camera (48px, bottom-right). This is the "closet building" row.

**Why:** Separating communication (orb + mic/video) from ingestion (capture + gallery + flip) makes each row have a clear purpose. The capture button is the largest element on screen (72px white circle, iPhone Camera-style) because closet building is the main value loop. The orb stays as the identity/communication anchor in its own row.

---

## 5. Photo Filmstrip + Destination Picker

**Decision:** Two destination buttons when photos are captured: **"Add to Closet"** (default) and **"Show Eura"**.

- Works identically in both voice and text mode — same filmstrip, same buttons
- **Add to Closet** runs the full pipeline (segmentation, embedding, categorization) via background processing
- **Show Eura** sends photos to the text conversation as ephemeral context (switches to text mode if in voice mode)
- "Add to Closet" is the primary/default because closet building is the core value loop
- Photo grading (blur, lighting, resolution) is **advisory only** — it never blocks either path

**Why:** Users predominantly use Eura to build their closet. "Show Eura" is secondary — for getting opinions on items before deciding to add them.

---

## 6. Gallery Picker in Voice Mode

**Decision:** Users can add photos from their camera roll in **both** voice and text mode.

- Gallery picker button is in the bottom control row (voice mode) and in the MessageInput attachment button (text mode)
- Photos from gallery go into the same filmstrip as captured photos
- Same destination picker applies (Add to Closet / Show Eura)

**Why:** Not everyone wants to take a live photo. Being able to add from camera roll (e.g., a screenshot from a store, a saved photo) is essential for closet building.

---

## 7. Text Mode Attachments

**Decision:** Text mode attachments use the **same filmstrip** as voice mode, NOT a single inline attachment.

- Tapping the attachment button in MessageInput opens the gallery picker and adds to the filmstrip
- Default destination is "Add to Closet" (not "Show Eura")
- If user wants Eura's opinion, they explicitly tap "Show Eura"

**Why:** Consistency across modes. The filmstrip supports batch operations (add 10 photos at once). Having a different single-attachment flow in text mode would be confusing.

---

## 8. Taste Learning

**Decision:** Implicit learning from conversations. No explicit "save to taste profile" action during chat.

- Eura learns preferences from what users say (e.g., "I love oversized fits", "I don't wear yellow")
- Taste Profile screen exists for explicit preference management
- User-initiated save to Taste Profile is possible but not prompted during conversation

---

## Open Questions

- **Base64 vs multipart for photo uploads:** Currently sending photos as base64 in JSON. May need to switch to multipart/form-data for larger batches to avoid memory pressure.
