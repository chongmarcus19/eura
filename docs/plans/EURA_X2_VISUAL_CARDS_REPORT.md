# X2 — Visual reference cards: do they fire, and under what flag state

**Item:** X2, 2026-08-24 Truth & Judgment round. **Report-only.**
`EURA_VISUAL_CARDS_ENABLED` is **not flipped** — that is a product call, per the
greenlight.

---

## 1. The answer

**Cards do not fire anywhere, on EC2 or locally, and the reason is the flag.** The
pipeline behind it is complete and wired end to end; nothing is broken.

Wahab reports cards working in the app. That is consistent: the app is a different
delivery door (`api/routes/hume.py:434 push_reference_cards`, and the text door at
`api/routes/conversation.py:579`), and whichever environment serves it has the flag
on. The harness box does not.

---

## 2. The correction that matters, and it is the opposite of what the code says

`utils/config.py:611-625` carries this comment:

> DEFAULT OFF. Call-time read (mirrors EURA_SHOP_ENABLED) so a flip takes effect on
> the next request rather than the next deploy.

**The comment is wrong.** The assignment is module-level, so `os.getenv` runs once at
**import**. Demonstrated directly:

```
at import:                          False
after setting env, WITHOUT reload:  False
after importlib.reload:             True
```

`services/mart/reference_card.py:843-847` does read the module *attribute* at call
time (`getattr(cfg, "EURA_VISUAL_CARDS_ENABLED", False)`), which is why tests can
monkeypatch it — but the attribute itself was computed at import.

**Operationally: setting `EURA_VISUAL_CARDS_ENABLED=1` on a running box does nothing
until the process restarts.** Anyone enabling this for a batch and reading the result
would conclude the pipeline is broken when the flag simply never took effect.

`EURA_SHOP_ENABLED` (`config.py:206`) has the identical shape, so the "mirrors" half
of the comment is true and the "call-time" half is wrong about both.

---

## 3. What the pipeline actually does

Verified by reading each hop:

1. `resolve_reference_cards` (`reference_card.py:830`) — flag gate at `:845`, then
   `extract_garments`, per-phrase text gates (interrogative / recap / novelty), a
   `gather` of lookups, slot-ordered, capped at `MAX_REFERENCE_CARDS = 6`.
2. Card shape `{item_name, image_url, product_url, brand}` (`:1013-1018`); a card
   with no `item_name` or no `image_url` is dropped.
3. `MiraController._maybe_reference_cards` (`chat_handlers.py:1655`) — returns `[]` on
   every failure path, and early-returns `[]` when `shop_pending_offered` is set,
   because a shop turn owns the card surface.
4. Attached at `result["data"]["reference_cards"]` from four call sites.
5. Harness: `eura_mcp/server.py:718-730` lifts them **whether or not the flag is on** —
   explicitly by design, and the comment there is right that `[]` on every turn "is
   itself the answer to half of A16".

---

## 4. What this round changed

Capture was never the gap. Two things were:

- **No scorecard field at all.** `reference_cards` appeared nowhere in
  `coach_scorecard.py`, so "did cards fire on this run" could only be answered by
  opening a transcript. Now `reference_cards` (count) and `card_turns`.
  **Reported, never gated** — the flag is default-off, so zero is the expected
  reading and must not fail a run.
- **The URLs were dropped from the human artifact.** They were captured in `run.json`
  and the transcript printed only name + brand. Commerce curation is the widest
  competitive gap per the voice review, and it was invisible in every transcript we
  produce. A card you cannot see is a card nobody can judge. The transcript now
  prints `img:` and `buy:` under each `[CARD]` line.

---

## 5. What is still unanswered

- **Card QUALITY is unreviewed and stays unreviewed until the flag is on somewhere the
  harness can reach.** The plumbing is now in place to review it the moment it is.
- **The product decision itself.** Whether to enable it, and where, is not CC's call
  and is not made here.
- **The app path is unverified from this side.** Wahab's report is the only evidence
  cards render in the phone UI; nothing in the harness exercises
  `push_reference_cards`.

---

## 6. Recommendation, offered not taken

If the intent is to review curation in the next batch, the flag has to be set in the
EC2 environment **and the backend restarted** — not set on a running box. That single
fact is the most useful thing in this report, because the natural way to try it is the
way that silently does nothing.
