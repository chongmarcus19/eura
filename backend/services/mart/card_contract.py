"""The product-card wire contract — one definition, every door.

The phone renders a shop turn's picks from two completely different transports: the voice path
pushes them over the sidecar WebSocket (`api/routes/hume.py`), and the text path attaches them to
the assistant message (`api/routes/conversation.py`). Both send the SAME card, and the fields are
whitelisted rather than passed through — the engine's dicts also carry its own business
(`category`, `immersive_token`, and whatever it grows next) and the phone should not start
depending on fields nobody promised it.

This lives in `services/mart/` rather than beside either route because neither transport owns the
contract. A route module importing a private constant out of another route module would make the
text door depend on the CLM endpoint, which is backwards: the card is the mart's output, and both
doors are consumers of it.
"""

from __future__ import annotations

# Exactly the fields a product card renders. Frontend mirror: `ShopProduct` in
# frontend/src/hooks/useEuraSidecar.ts — keep the two in step.
SHOP_CARD_FIELDS: tuple[str, ...] = (
    "title",
    "brand",
    "price",
    "source",
    "source_type",
    "image_url",
    "product_url",
)

# The engine returns top_n=5 and Eura narrates 2-3 of them. Cap the wire at the engine's own top_n
# so a shop turn can never become a scroll.
MAX_SHOP_CARDS = 5
