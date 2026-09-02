# Thinking-ack copy — PROVISIONAL, NOT SIGNED OFF

Rendered by `backend/scripts/pre_render_ack_audio.py`. Keys here must match `LINES` in that
script AND `ACK_SINGLES` in `frontend/src/assets/euraAudio.ts`. A mismatch is a silent null at
the moment of the pause, not an error.

## What these are

A coaching turn is ~5.2s median and ~94% of it is model time; the wait cannot be shortened,
only covered. These play ~1s in, from the phone, while she is still thinking.

## The rule these copy lines follow

An ack fires BEFORE she has thought about the answer, so **it may not commit to anything.**
No "good question", no "I'd go with", nothing implying a direction she has not chosen. It has
to survive being followed by any answer at all — including a disagreement with the user.

Short is the point. Two words beats five. These are a breath, not a sentence.

## Lines

| key | line |
|---|---|
| `mm_okay` | Mm, okay. |
| `right` | Right. |
| `let_me_think` | Let me think. |
| `one_sec` | One sec. |
| `hmm` | Hmm. |
| `okay_so` | Okay. |

## Open questions for sign-off

- Six enough to avoid a tic within a session? The phone rotates and does not repeat inside a
  session, but six substantive turns in one sitting is ordinary.
- Is "Let me think." too close to the shop bridge line ("Let me pull a few options. One sec.")?
  Two different waits that sound alike may read as one stuck behaviour.
- Delivery direction is in the render script (`DELIVERY`) — quiet, unhurried, trailing. Worth
  a listen against her live voice before this ships.
