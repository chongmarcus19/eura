"""
Deterministic flat-lay collage renderer for outfit visualization.

Arranges background-removed clothing items on a canvas in a natural flat-lay
layout. Same items always produce the same output (no randomness, no API calls).

Layout zones:
  HAT         – centered above TOP, small
  TOP/OUTER   – main body upper zone
  BOTTOM/FULL – main body lower zone
  FEET        – shoes, footer left/center
  BAG         – footer right of shoes
  SIDE_ACCENT – small jewelry/watches in a right-side column alongside body

Uses width-first scaling so all body garments render at the same visual width
regardless of source aspect ratio.
"""

import io
import logging
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageFilter

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Category -> Zone mapping
# ---------------------------------------------------------------------------
CATEGORY_ZONE_MAP: Dict[str, str] = {
    # Canonical
    "top": "TOP",
    "pants": "BOTTOM",
    "dress": "FULL",
    "skirt": "BOTTOM",
    "shoes": "FEET",
    "bag": "BAG",
    "accessories": "SIDE_ACCENT",
    # Non-canonical
    "outerwear": "OUTER",
    "shorts": "BOTTOM",
    "upper_clothes": "TOP",
}

# Subcategories that override zone (accessories → HAT)
SUBCATEGORY_ZONE_OVERRIDE: Dict[str, str] = {
    "hat": "HAT",
    "cap": "HAT",
    "beanie": "HAT",
    "bag": "BAG",          # accessories with subcategory=bag → footer
    "backpack": "BAG",
    "purse": "BAG",
    "tote": "BAG",
}

LAYER_POSITIONS_OUTER = frozenset({"outer", "mid"})

# Paste order (first = furthest back)
PASTE_ORDER = ["OUTER", "HAT", "TOP", "FULL", "BOTTOM", "FEET", "BAG", "SIDE_ACCENT"]

# ---------------------------------------------------------------------------
# Layout constants
# ---------------------------------------------------------------------------
TOP_WIDTH_FRAC = 0.48
BOTTOM_WIDTH_FRAC = 0.48
FULL_WIDTH_FRAC = 0.48
OUTER_WIDTH_FRAC = 0.52
FEET_WIDTH_FRAC = 0.22
BAG_WIDTH_FRAC = 0.20
HAT_WIDTH_FRAC = 0.18
SIDE_ACCENT_WIDTH_FRAC = 0.13   # Small — jewelry/watches are detail items
SIDE_ACCENT_ITEM_MAX_H = 0.10   # Each side accent item max 10% canvas height

TOP_MAX_HEIGHT_FRAC = 0.36
BOTTOM_MAX_HEIGHT_FRAC = 0.48
FULL_MAX_HEIGHT_FRAC = 0.55
SINGLE_ITEM_FRAC = 0.50

CROSS_ZONE_MIN_RATIO = 0.75
MIN_BODY_WIDTH_FRAC = 0.40

SHORTS_WIDTH_MULTIPLIER = 0.78
SHORTS_CATEGORIES = frozenset({"shorts"})
SHORTS_ASPECT_THRESHOLD = 0.85

GAP_BODY_PX = 5              # Top ↔ bottom (tight — core outfit)
GAP_FEET_PX = 5              # Bottom ↔ shoes
GAP_HAT_PX = 2               # Hat ↔ top (tight — hat "belongs" to outfit)
SIDE_BY_SIDE_SPACING = 10
SIDE_ACCENT_GAP = 15          # Gap between stacked side accent items

CANVAS_BG = (250, 250, 248, 255)

OUTER_X_CENTER = 0.43
FEET_X_CENTER = 0.47
BAG_X_CENTER = 0.72           # Footer bag position (right of shoes)
SIDE_ACCENT_X_CENTER = 0.82   # Right-side column position

MAX_SIDE_ACCENTS = 3
MAX_FOOTER_BAGS = 1


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_collage(
    items: List[Dict],
    canvas_size: Tuple[int, int] = (900, 1200),
    shadow_enabled: bool = True,
    shadow_opacity: float = 0.15,
) -> bytes:
    cw, ch = canvas_size
    canvas = Image.new("RGBA", (cw, ch), CANVAS_BG)

    # -- Categorise items into zone buckets -----------------------------------
    zone_buckets: Dict[str, List[Dict]] = {z: [] for z in PASTE_ORDER}

    for item in items:
        img_bytes = item.get("image_data")
        if not img_bytes:
            logger.error("Item %s has no image data — skipping", item.get("item_id", "?"))
            continue

        cat = (item.get("category") or "top").lower().strip()
        subcat = (item.get("subcategory") or "").lower().strip()
        zone = CATEGORY_ZONE_MAP.get(cat)
        if zone is None:
            logger.warning("Unknown category '%s' — defaulting to TOP zone", cat)
            zone = "TOP"

        # Subcategory overrides (hat→HAT, bag→BAG, etc.)
        if subcat in SUBCATEGORY_ZONE_OVERRIDE:
            zone = SUBCATEGORY_ZONE_OVERRIDE[subcat]

        # Outerwear via layer_position
        lp = (item.get("layer_position") or "").lower().strip()
        if zone == "TOP" and lp in LAYER_POSITIONS_OUTER:
            zone = "OUTER"

        try:
            img = Image.open(io.BytesIO(bytes(img_bytes)))
            if img.mode != "RGBA":
                img = img.convert("RGBA")
        except Exception as e:
            logger.error("Failed to open image for item %s: %s", item.get("item_id", "?"), e)
            continue

        zone_buckets[zone].append({
            "img": img,
            "category": cat,
            "layer_position": lp,
        })

    # Sort for determinism
    for zone in zone_buckets:
        zone_buckets[zone].sort(key=lambda x: x["category"])

    # Cap zones
    if len(zone_buckets["SIDE_ACCENT"]) > MAX_SIDE_ACCENTS:
        zone_buckets["SIDE_ACCENT"] = zone_buckets["SIDE_ACCENT"][:MAX_SIDE_ACCENTS]
    if len(zone_buckets["BAG"]) > MAX_FOOTER_BAGS:
        zone_buckets["BAG"] = zone_buckets["BAG"][:MAX_FOOTER_BAGS]

    # -- Single-item shortcut -------------------------------------------------
    total_items = sum(len(b) for b in zone_buckets.values())
    if total_items == 0:
        return _canvas_to_bytes(canvas)

    if total_items == 1:
        entry = next(e for bucket in zone_buckets.values() for e in bucket)
        img = autocrop_transparent(entry["img"])
        target_w = int(cw * SINGLE_ITEM_FRAC)
        max_h = int(ch * 0.55)
        img = _scale_to_width(img, target_w, max_h)
        if shadow_enabled:
            img = add_drop_shadow(img, opacity=shadow_opacity)
        _paste_centered(canvas, img, cw // 2, ch // 2)
        return _canvas_to_bytes(canvas)

    # -- Resolve FULL zone (dress replaces TOP + BOTTOM) ----------------------
    if zone_buckets["FULL"]:
        if zone_buckets["TOP"] or zone_buckets["OUTER"] or zone_buckets["BOTTOM"]:
            zone_buckets["BOTTOM"].extend(zone_buckets["FULL"])
            zone_buckets["FULL"] = []

    # -- Resolve OUTER + TOP --------------------------------------------------
    if zone_buckets["OUTER"] and not zone_buckets["TOP"]:
        zone_buckets["TOP"] = [zone_buckets["OUTER"].pop(0)]

    # -- Cross-zone width harmonization ---------------------------------------
    top_target_w = int(cw * TOP_WIDTH_FRAC)
    top_max_h = int(ch * TOP_MAX_HEIGHT_FRAC)
    bottom_max_h = int(ch * BOTTOM_MAX_HEIGHT_FRAC)

    # Autocrop body items
    for zone_name in ("HAT", "TOP", "OUTER", "BOTTOM", "FULL"):
        for entry in zone_buckets[zone_name]:
            entry["img"] = autocrop_transparent(entry["img"])

    anchor_width = top_target_w
    if zone_buckets["TOP"]:
        anchor_width = _achievable_width(zone_buckets["TOP"][0]["img"], top_target_w, top_max_h)

    body_width = anchor_width
    if zone_buckets["TOP"] and zone_buckets["BOTTOM"]:
        bottom_achievable = min(
            _achievable_width(e["img"], anchor_width, bottom_max_h)
            for e in zone_buckets["BOTTOM"]
        )
        ratio = bottom_achievable / anchor_width if anchor_width > 0 else 1.0
        if ratio >= CROSS_ZONE_MIN_RATIO:
            body_width = anchor_width
        else:
            body_width = max(
                int(bottom_achievable / CROSS_ZONE_MIN_RATIO),
                int(cw * MIN_BODY_WIDTH_FRAC),
            )

    # -- Body-column height compression ----------------------------------------
    # Only vertical body zones need compression; SIDE_ACCENT floats to the side.
    ZONE_HEIGHT_FRAC = {
        "HAT": 0.12, "TOP": TOP_MAX_HEIGHT_FRAC, "BOTTOM": BOTTOM_MAX_HEIGHT_FRAC,
        "FULL": FULL_MAX_HEIGHT_FRAC, "FEET": 0.18,
    }
    active_body_zones = [z for z in ("HAT", "TOP", "FULL", "BOTTOM", "FEET") if zone_buckets[z]]
    total_frac = sum(ZONE_HEIGHT_FRAC[z] for z in active_body_zones)
    padding_px = 40
    gap_count = max(0, len(active_body_zones) - 1)
    shadow_overhead = len(active_body_zones) * _shadow_expand() * 2 if shadow_enabled else 0
    available_frac = (ch - padding_px - gap_count * GAP_BODY_PX - shadow_overhead) / ch

    compress = 1.0
    if total_frac > available_frac:
        compress = available_frac / total_frac
        logger.info("Compressing body zone heights by %.2f (%.0f%% -> %.0f%%)",
                     compress, total_frac * 100, available_frac * 100)

    top_max_h = int(ch * TOP_MAX_HEIGHT_FRAC * compress)
    bottom_max_h = int(ch * BOTTOM_MAX_HEIGHT_FRAC * compress)

    ZONE_SIZING = {
        "HAT":          (int(cw * HAT_WIDTH_FRAC),          int(ch * 0.12 * compress)),
        "TOP":          (body_width,                        top_max_h),
        "BOTTOM":       (body_width,                        bottom_max_h),
        "FULL":         (int(cw * FULL_WIDTH_FRAC),         int(ch * FULL_MAX_HEIGHT_FRAC * compress)),
        "OUTER":        (int(cw * OUTER_WIDTH_FRAC),        top_max_h),
        "FEET":         (int(cw * FEET_WIDTH_FRAC),         int(ch * 0.18 * compress)),
        "BAG":          (int(cw * BAG_WIDTH_FRAC),          int(ch * 0.15 * compress)),
        "SIDE_ACCENT":  (int(cw * SIDE_ACCENT_WIDTH_FRAC), int(ch * SIDE_ACCENT_ITEM_MAX_H)),
    }

    # -- Render each zone -----------------------------------------------------
    rendered: Dict[str, List[Image.Image]] = {}

    for zone_name in PASTE_ORDER:
        entries = zone_buckets[zone_name]
        if not entries:
            continue
        tw, mh = ZONE_SIZING[zone_name]
        zone_imgs = []
        for entry in entries:
            img = entry["img"]
            if zone_name in ("FEET", "BAG", "SIDE_ACCENT"):
                img = autocrop_transparent(img)
            entry_tw = tw
            if zone_name == "BOTTOM":
                is_shorts = entry.get("category") in SHORTS_CATEGORIES
                w, h = img.size
                if not is_shorts and h > 0 and (w / h) > SHORTS_ASPECT_THRESHOLD:
                    is_shorts = True
                if is_shorts:
                    entry_tw = int(tw * SHORTS_WIDTH_MULTIPLIER)
            img = _scale_to_width(img, entry_tw, mh)
            if shadow_enabled:
                img = add_drop_shadow(img, opacity=shadow_opacity)
            zone_imgs.append(img)
        rendered[zone_name] = zone_imgs

    # -- Build vertical stack (body column only) ------------------------------
    # SIDE_ACCENT and BAG are placed separately — they don't affect body height.
    BODY_ZONES = ("HAT", "TOP", "FULL", "BOTTOM", "FEET")

    rows = []
    for zone_name in BODY_ZONES:
        if zone_name not in rendered:
            continue
        row_h = max(img.height for img in rendered[zone_name])
        if not rows:
            gap = 0
        elif zone_name in ("TOP", "FULL") and rows[-1][0] == "HAT":
            gap = GAP_HAT_PX
        elif zone_name == "FEET":
            gap = GAP_FEET_PX
        else:
            gap = GAP_BODY_PX
        rows.append((zone_name, row_h, gap))

    total_height = sum(h + g for _, h, g in rows)
    y_cursor = max(20, (ch - total_height) // 2)

    paste_cmds = []
    zone_cy = {}

    for zone_name, row_h, gap in rows:
        y_cursor += gap
        cy = y_cursor + row_h // 2
        zone_cy[zone_name] = cy

        imgs = rendered[zone_name]
        if len(imgs) == 1:
            cx = cw // 2
            if zone_name == "FEET":
                # Shift shoes left when BAG is in footer
                if "BAG" in rendered:
                    cx = int(cw * 0.42)
                else:
                    cx = int(cw * FEET_X_CENTER)
            paste_cmds.append((zone_name, imgs[0], cx, cy))
        else:
            total_w = sum(img.width for img in imgs) + SIDE_BY_SIDE_SPACING * (len(imgs) - 1)
            start_x = (cw - total_w) // 2
            for img in imgs:
                cx = start_x + img.width // 2
                paste_cmds.append((zone_name, img, cx, cy))
                start_x += img.width + SIDE_BY_SIDE_SPACING

        y_cursor += row_h

    # -- Paste onto canvas in z-order -----------------------------------------

    # 1) OUTER behind everything
    if "OUTER" in rendered and "TOP" in zone_cy:
        for img in rendered["OUTER"]:
            _paste_centered(canvas, img, int(cw * OUTER_X_CENTER), zone_cy["TOP"],
                            has_shadow=shadow_enabled)

    # 2) Main body items
    for zone_name, img, cx, cy in paste_cmds:
        _paste_centered(canvas, img, cx, cy, has_shadow=shadow_enabled)

    # 3) BAG in footer row (right of shoes)
    if "BAG" in rendered:
        ref_zone = "FEET" if "FEET" in zone_cy else ("BOTTOM" if "BOTTOM" in zone_cy else None)
        if ref_zone:
            for img in rendered["BAG"]:
                _paste_centered(canvas, img, int(cw * BAG_X_CENTER), zone_cy[ref_zone],
                                has_shadow=shadow_enabled)

    # 4) SIDE_ACCENT: right column alongside body (TOP→BOTTOM span)
    if "SIDE_ACCENT" in rendered:
        accent_imgs = rendered["SIDE_ACCENT"]
        # Compute vertical center of the body span (TOP to BOTTOM)
        body_top_cy = zone_cy.get("TOP", zone_cy.get("FULL", zone_cy.get("BOTTOM", ch // 2)))
        body_bot_cy = zone_cy.get("BOTTOM", zone_cy.get("FULL", zone_cy.get("TOP", ch // 2)))
        body_mid_y = (body_top_cy + body_bot_cy) // 2

        # Stack accent items vertically, centered on body midpoint
        total_accent_h = (sum(img.height for img in accent_imgs)
                          + SIDE_ACCENT_GAP * (len(accent_imgs) - 1))
        y_start = body_mid_y - total_accent_h // 2
        accent_cx = int(cw * SIDE_ACCENT_X_CENTER)

        for img in accent_imgs:
            item_cy = y_start + img.height // 2
            _paste_centered(canvas, img, accent_cx, item_cy, has_shadow=shadow_enabled)
            y_start += img.height + SIDE_ACCENT_GAP

    return _canvas_to_bytes(canvas)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def autocrop_transparent(image: Image.Image, padding: int = 5) -> Image.Image:
    """Trim transparent borders to content bounding box + padding."""
    if image.mode != "RGBA":
        return image
    alpha = image.getchannel("A")
    bbox = alpha.getbbox()
    if bbox is None:
        return image
    left, upper, right, lower = bbox
    left = max(0, left - padding)
    upper = max(0, upper - padding)
    right = min(image.width, right + padding)
    lower = min(image.height, lower + padding)
    return image.crop((left, upper, right, lower))


def _achievable_width(img: Image.Image, target_width: int, max_height: int) -> int:
    w, h = img.size
    if w == 0 or h == 0:
        return target_width
    scale = target_width / w
    if int(h * scale) > max_height:
        scale = max_height / h
    return max(1, int(w * scale))


def _scale_to_width(
    img: Image.Image,
    target_width: int,
    max_height: int,
) -> Image.Image:
    """Scale to target width, preserving aspect ratio, capping at max_height."""
    w, h = img.size
    if w == 0 or h == 0:
        return img
    scale = target_width / w
    if int(h * scale) > max_height:
        scale = max_height / h
    new_w = max(1, int(w * scale))
    new_h = max(1, int(h * scale))
    return img.resize((new_w, new_h), Image.Resampling.LANCZOS)


def resize_and_center(
    img: Image.Image,
    target_width: int,
    target_height: int,
    max_scale: float = 1.0,
) -> Image.Image:
    """Scale to fit target bounds while preserving aspect ratio."""
    available_w = int(target_width * max_scale)
    available_h = int(target_height * max_scale)
    orig_w, orig_h = img.size
    if orig_w == 0 or orig_h == 0:
        return img
    scale = min(available_w / orig_w, available_h / orig_h)
    new_w = max(1, int(orig_w * scale))
    new_h = max(1, int(orig_h * scale))
    return img.resize((new_w, new_h), Image.Resampling.LANCZOS)


def add_drop_shadow(
    image: Image.Image,
    offset: Tuple[int, int] = (4, 4),
    blur_radius: int = 8,
    opacity: float = 0.15,
) -> Image.Image:
    """Add a subtle drop shadow behind an RGBA image."""
    if image.mode != "RGBA":
        return image

    expand = _shadow_expand(offset, blur_radius)
    result_w = image.width + expand * 2
    result_h = image.height + expand * 2

    shadow = Image.new("RGBA", (result_w, result_h), (0, 0, 0, 0))
    alpha = image.getchannel("A")
    shadow_alpha = alpha.point(lambda p: int(p * opacity))
    shadow_img = Image.new("RGBA", image.size, (0, 0, 0, 255))
    shadow_img.putalpha(shadow_alpha)
    shadow.paste(shadow_img, (expand + offset[0], expand + offset[1]), shadow_img)
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    shadow.paste(image, (expand, expand), image)
    return shadow


def _shadow_expand(
    offset: Tuple[int, int] = (4, 4), blur_radius: int = 8
) -> int:
    """Return the padding added per side by add_drop_shadow."""
    return blur_radius * 2 + max(abs(offset[0]), abs(offset[1]))


def _paste_centered(
    canvas: Image.Image,
    img: Image.Image,
    cx: int,
    cy: int,
    has_shadow: bool = True,
) -> None:
    """Paste img centered at (cx, cy), compensating for shadow expansion."""
    if has_shadow:
        expand = _shadow_expand()
        content_w = img.width - expand * 2
        content_h = img.height - expand * 2
        x = cx - (expand + content_w // 2)
        y = cy - (expand + content_h // 2)
    else:
        x = cx - img.width // 2
        y = cy - img.height // 2
    canvas.paste(img, (x, y), img)


def _canvas_to_bytes(canvas: Image.Image) -> bytes:
    """Convert canvas to optimised PNG bytes."""
    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Compact collage — overlapping flat-lay for thumbnails
# ---------------------------------------------------------------------------

# Compact zone mapping reuses CATEGORY_ZONE_MAP / SUBCATEGORY_ZONE_OVERRIDE
# but maps to a simpler set of placement slots.

# Compact z-order (back → front): BOTTOM → FULL → TOP → OUTER → FEET → BAG → HAT → ACCENT
COMPACT_PASTE_ORDER = ["BOTTOM", "FULL", "TOP", "OUTER", "FEET", "BAG", "HAT", "SIDE_ACCENT"]


def generate_compact_collage(
    items: List[Dict],
    canvas_size: Tuple[int, int] = (500, 500),
    shadow_enabled: bool = True,
    shadow_opacity: float = 0.12,
) -> bytes:
    """
    Generate a compact, overlapping flat-lay collage for outfit thumbnails.

    Items overlap intentionally (30-50%) creating depth and visual cohesion,
    like clothes laid out on a bed for an outfit photo.

    Args:
        items: list of dicts with image_data, category, subcategory, layer_position
        canvas_size: (width, height) — default 500x500 square
        shadow_enabled: add drop shadows for depth
        shadow_opacity: shadow intensity

    Returns:
        PNG bytes
    """
    cw, ch = canvas_size
    canvas = Image.new("RGBA", (cw, ch), CANVAS_BG)

    zone_buckets = _compact_bucket_items(items)
    total_items = sum(len(b) for b in zone_buckets.values())
    if total_items == 0:
        return _canvas_to_bytes(canvas)
    if total_items == 1:
        return _compact_single_item(canvas, zone_buckets, cw, ch, shadow_enabled, shadow_opacity)

    _compact_resolve_zones(zone_buckets)
    for zone in COMPACT_PASTE_ORDER:
        for entry in zone_buckets[zone]:
            entry["img"] = autocrop_transparent(entry["img"])

    # -- Scale and place each zone -------------------------------------------
    # All positions are (cx, cy) as fractions of canvas, plus target width frac.
    # Items are placed in COMPACT_PASTE_ORDER (back to front).

    def _scale_and_shadow(img, width_frac, max_h_frac):
        tw = int(cw * width_frac)
        mh = int(ch * max_h_frac)
        img = _scale_to_width(img, tw, mh)
        if shadow_enabled:
            img = add_drop_shadow(img, opacity=shadow_opacity)
        return img

    # BOTTOM — base layer, center-low
    if zone_buckets["BOTTOM"]:
        img = zone_buckets["BOTTOM"][0]["img"]
        img = _scale_and_shadow(img, 0.55, 0.65)
        _paste_centered(canvas, img, int(cw * 0.48), int(ch * 0.62))

    # FULL (dress) — fills center if no top+bottom
    if zone_buckets["FULL"]:
        img = zone_buckets["FULL"][0]["img"]
        img = _scale_and_shadow(img, 0.60, 0.80)
        _paste_centered(canvas, img, int(cw * 0.48), int(ch * 0.48))

    # TOP — overlaps waistband of bottom by ~25%
    if zone_buckets["TOP"]:
        img = zone_buckets["TOP"][0]["img"]
        img = _scale_and_shadow(img, 0.58, 0.50)
        # Position: center-high, overlapping bottom's top edge
        top_cy = int(ch * 0.33)
        if not zone_buckets["BOTTOM"] and not zone_buckets["FULL"]:
            top_cy = int(ch * 0.45)  # No bottom — center more
        _paste_centered(canvas, img, int(cw * 0.46), top_cy)

    # OUTER — over top, offset right
    if zone_buckets["OUTER"]:
        img = zone_buckets["OUTER"][0]["img"]
        img = _scale_and_shadow(img, 0.55, 0.50)
        _paste_centered(canvas, img, int(cw * 0.55), int(ch * 0.35))

    # FEET — bottom-right corner, small, overlapping pants hem
    if zone_buckets["FEET"]:
        img = zone_buckets["FEET"][0]["img"]
        img = _scale_and_shadow(img, 0.18, 0.20)
        _paste_centered(canvas, img, int(cw * 0.78), int(ch * 0.85))

    # BAG — bottom-left area
    if zone_buckets["BAG"]:
        img = zone_buckets["BAG"][0]["img"]
        img = _scale_and_shadow(img, 0.16, 0.18)
        _paste_centered(canvas, img, int(cw * 0.18), int(ch * 0.82))

    # HAT — top-right corner, overlapping shoulder area
    if zone_buckets["HAT"]:
        img = zone_buckets["HAT"][0]["img"]
        img = _scale_and_shadow(img, 0.22, 0.20)
        _paste_centered(canvas, img, int(cw * 0.78), int(ch * 0.15))

    # SIDE_ACCENT (jewelry/watches) — small, scattered in open space
    if zone_buckets["SIDE_ACCENT"]:
        # Place up to 2 small accent items in open corners
        accent_positions = [
            (0.15, 0.18),   # top-left
            (0.85, 0.55),   # mid-right
        ]
        for i, entry in enumerate(zone_buckets["SIDE_ACCENT"][:2]):
            img = entry["img"]
            img = _scale_and_shadow(img, 0.10, 0.12)
            px, py = accent_positions[i]
            _paste_centered(canvas, img, int(cw * px), int(ch * py))

    return _canvas_to_bytes(canvas)


def generate_compact_collage_b(
    items: List[Dict],
    canvas_size: Tuple[int, int] = (500, 500),
    shadow_enabled: bool = True,
    shadow_opacity: float = 0.12,
) -> bytes:
    """Option B: Centered overlap — tighter stack, everything centered.

    More like a Pinterest outfit grid: top overlaps bottom heavily,
    shoes bottom-center, hat top-center, accents scatter around edges.
    Feels more composed and symmetrical.
    """
    cw, ch = canvas_size
    canvas = Image.new("RGBA", (cw, ch), CANVAS_BG)

    zone_buckets = _compact_bucket_items(items)
    total_items = sum(len(b) for b in zone_buckets.values())
    if total_items == 0:
        return _canvas_to_bytes(canvas)
    if total_items == 1:
        return _compact_single_item(canvas, zone_buckets, cw, ch, shadow_enabled, shadow_opacity)

    _compact_resolve_zones(zone_buckets)
    for zone in COMPACT_PASTE_ORDER:
        for entry in zone_buckets[zone]:
            entry["img"] = autocrop_transparent(entry["img"])

    def _ss(img, wf, hf):
        img = _scale_to_width(img, int(cw * wf), int(ch * hf))
        if shadow_enabled:
            img = add_drop_shadow(img, opacity=shadow_opacity)
        return img

    # BOTTOM — center, lower half
    if zone_buckets["BOTTOM"]:
        img = _ss(zone_buckets["BOTTOM"][0]["img"], 0.50, 0.58)
        _paste_centered(canvas, img, int(cw * 0.50), int(ch * 0.60))

    # FULL
    if zone_buckets["FULL"]:
        img = _ss(zone_buckets["FULL"][0]["img"], 0.55, 0.75)
        _paste_centered(canvas, img, int(cw * 0.50), int(ch * 0.48))

    # TOP — center, overlapping bottom waistband ~35%
    if zone_buckets["TOP"]:
        img = _ss(zone_buckets["TOP"][0]["img"], 0.55, 0.48)
        cy = int(ch * 0.32) if zone_buckets["BOTTOM"] else int(ch * 0.42)
        _paste_centered(canvas, img, int(cw * 0.50), cy)

    # OUTER — behind/over top, slightly offset
    if zone_buckets["OUTER"]:
        img = _ss(zone_buckets["OUTER"][0]["img"], 0.52, 0.48)
        _paste_centered(canvas, img, int(cw * 0.53), int(ch * 0.34))

    # FEET — bottom center, small
    if zone_buckets["FEET"]:
        img = _ss(zone_buckets["FEET"][0]["img"], 0.16, 0.16)
        _paste_centered(canvas, img, int(cw * 0.50), int(ch * 0.90))

    # BAG — bottom-right
    if zone_buckets["BAG"]:
        img = _ss(zone_buckets["BAG"][0]["img"], 0.14, 0.16)
        _paste_centered(canvas, img, int(cw * 0.82), int(ch * 0.85))

    # HAT — top center, overlapping top's collar
    if zone_buckets["HAT"]:
        img = _ss(zone_buckets["HAT"][0]["img"], 0.20, 0.18)
        _paste_centered(canvas, img, int(cw * 0.50), int(ch * 0.10))

    # SIDE_ACCENT — small, edges
    if zone_buckets["SIDE_ACCENT"]:
        positions = [(0.12, 0.25), (0.88, 0.50)]
        for i, entry in enumerate(zone_buckets["SIDE_ACCENT"][:2]):
            img = _ss(entry["img"], 0.09, 0.10)
            _paste_centered(canvas, img, int(cw * positions[i][0]), int(ch * positions[i][1]))

    return _canvas_to_bytes(canvas)


def generate_compact_collage_c(
    items: List[Dict],
    canvas_size: Tuple[int, int] = (500, 500),
    shadow_enabled: bool = True,
    shadow_opacity: float = 0.12,
) -> bytes:
    """Option C: Cascading diagonal — editorial magazine style.

    Items cascade from top-left to bottom-right, each overlapping the previous.
    Creates a dynamic, editorial feel. Accessories fill open corners.
    """
    cw, ch = canvas_size
    canvas = Image.new("RGBA", (cw, ch), CANVAS_BG)

    zone_buckets = _compact_bucket_items(items)
    total_items = sum(len(b) for b in zone_buckets.values())
    if total_items == 0:
        return _canvas_to_bytes(canvas)
    if total_items == 1:
        return _compact_single_item(canvas, zone_buckets, cw, ch, shadow_enabled, shadow_opacity)

    _compact_resolve_zones(zone_buckets)
    for zone in COMPACT_PASTE_ORDER:
        for entry in zone_buckets[zone]:
            entry["img"] = autocrop_transparent(entry["img"])

    def _ss(img, wf, hf):
        img = _scale_to_width(img, int(cw * wf), int(ch * hf))
        if shadow_enabled:
            img = add_drop_shadow(img, opacity=shadow_opacity)
        return img

    # BOTTOM — right-center, lower, rotated feel via offset
    if zone_buckets["BOTTOM"]:
        img = _ss(zone_buckets["BOTTOM"][0]["img"], 0.48, 0.60)
        _paste_centered(canvas, img, int(cw * 0.58), int(ch * 0.62))

    # FULL
    if zone_buckets["FULL"]:
        img = _ss(zone_buckets["FULL"][0]["img"], 0.55, 0.75)
        _paste_centered(canvas, img, int(cw * 0.50), int(ch * 0.48))

    # TOP — left-center, upper, overlapping bottom diagonally
    if zone_buckets["TOP"]:
        img = _ss(zone_buckets["TOP"][0]["img"], 0.55, 0.48)
        cy = int(ch * 0.30) if zone_buckets["BOTTOM"] else int(ch * 0.42)
        _paste_centered(canvas, img, int(cw * 0.40), cy)

    # OUTER — over top, more left
    if zone_buckets["OUTER"]:
        img = _ss(zone_buckets["OUTER"][0]["img"], 0.50, 0.48)
        _paste_centered(canvas, img, int(cw * 0.45), int(ch * 0.32))

    # FEET — bottom-right corner
    if zone_buckets["FEET"]:
        img = _ss(zone_buckets["FEET"][0]["img"], 0.17, 0.18)
        _paste_centered(canvas, img, int(cw * 0.82), int(ch * 0.88))

    # BAG — bottom-left
    if zone_buckets["BAG"]:
        img = _ss(zone_buckets["BAG"][0]["img"], 0.14, 0.16)
        _paste_centered(canvas, img, int(cw * 0.15), int(ch * 0.85))

    # HAT — top-right, overlapping shoulder
    if zone_buckets["HAT"]:
        img = _ss(zone_buckets["HAT"][0]["img"], 0.22, 0.20)
        _paste_centered(canvas, img, int(cw * 0.80), int(ch * 0.12))

    # SIDE_ACCENT — top-left and mid-right gaps
    if zone_buckets["SIDE_ACCENT"]:
        positions = [(0.10, 0.12), (0.90, 0.52)]
        for i, entry in enumerate(zone_buckets["SIDE_ACCENT"][:2]):
            img = _ss(entry["img"], 0.09, 0.10)
            _paste_centered(canvas, img, int(cw * positions[i][0]), int(ch * positions[i][1]))

    return _canvas_to_bytes(canvas)


# -- Shared helpers for compact collage variants --

def _compact_bucket_items(items: List[Dict]) -> Dict[str, List[Dict]]:
    """Bucket items into zones for compact collage (shared across variants)."""
    zone_buckets: Dict[str, List[Dict]] = {z: [] for z in COMPACT_PASTE_ORDER}
    for item in items:
        img_bytes = item.get("image_data")
        if not img_bytes:
            continue
        cat = (item.get("category") or "top").lower().strip()
        subcat = (item.get("subcategory") or "").lower().strip()
        zone = CATEGORY_ZONE_MAP.get(cat, "TOP")
        if subcat in SUBCATEGORY_ZONE_OVERRIDE:
            zone = SUBCATEGORY_ZONE_OVERRIDE[subcat]
        lp = (item.get("layer_position") or "").lower().strip()
        if zone == "TOP" and lp in LAYER_POSITIONS_OUTER:
            zone = "OUTER"
        try:
            img = Image.open(io.BytesIO(bytes(img_bytes)))
            if img.mode != "RGBA":
                img = img.convert("RGBA")
        except Exception:
            continue
        zone_buckets[zone].append({"img": img, "category": cat})
    for zone in zone_buckets:
        zone_buckets[zone].sort(key=lambda x: x["category"])
    return zone_buckets


def _compact_resolve_zones(zone_buckets: Dict[str, List[Dict]]) -> None:
    """Resolve dress/outerwear conflicts for compact collage."""
    if zone_buckets["FULL"]:
        if zone_buckets["TOP"] or zone_buckets["OUTER"] or zone_buckets["BOTTOM"]:
            zone_buckets["BOTTOM"].extend(zone_buckets["FULL"])
            zone_buckets["FULL"] = []
    if zone_buckets["OUTER"] and not zone_buckets["TOP"]:
        zone_buckets["TOP"] = [zone_buckets["OUTER"].pop(0)]


def _compact_single_item(canvas, zone_buckets, cw, ch, shadow_enabled, shadow_opacity):
    """Handle single-item shortcut for compact collage."""
    entry = next(e for bucket in zone_buckets.values() for e in bucket)
    img = autocrop_transparent(entry["img"])
    img = _scale_to_width(img, int(cw * 0.65), int(ch * 0.65))
    if shadow_enabled:
        img = add_drop_shadow(img, opacity=shadow_opacity)
    _paste_centered(canvas, img, cw // 2, ch // 2)
    return _canvas_to_bytes(canvas)


def generate_compact_collage_d(
    items: List[Dict],
    canvas_size: Tuple[int, int] = (500, 500),
    shadow_enabled: bool = True,
    shadow_opacity: float = 0.12,
) -> bytes:
    """Option D: Diagonal Scatter — breaks the vertical torso silhouette.

    Pants are rotated 10-15 degrees and placed bottom-left. Top overlaps from
    center/center-right at a slight counter-angle. This creates a diagonal
    composition that reads as 'clothes on a surface' rather than 'implied body'.

    Accessory distribution modeled on Image 7 (Option B 5-item):
      - bracelet/jewelry: top-left
      - hat: top-right
      - watch/2nd accent: mid-right
      - shoes: bottom-center
    """
    cw, ch = canvas_size
    canvas = Image.new("RGBA", (cw, ch), CANVAS_BG)

    zone_buckets = _compact_bucket_items(items)
    total_items = sum(len(b) for b in zone_buckets.values())
    if total_items == 0:
        return _canvas_to_bytes(canvas)
    if total_items == 1:
        return _compact_single_item(canvas, zone_buckets, cw, ch, shadow_enabled, shadow_opacity)

    _compact_resolve_zones(zone_buckets)
    for zone in COMPACT_PASTE_ORDER:
        for entry in zone_buckets[zone]:
            entry["img"] = autocrop_transparent(entry["img"])

    def _ss(img, wf, hf):
        tw = int(cw * wf)
        mh = int(ch * hf)
        img = _scale_to_width(img, tw, mh)
        if shadow_enabled:
            img = add_drop_shadow(img, opacity=shadow_opacity)
        return img

    def _paste_rotated(canvas, img, cx, cy, angle_deg):
        """Paste img rotated by angle_deg, centered at (cx, cy)."""
        rotated = img.rotate(angle_deg, resample=Image.Resampling.BICUBIC,
                             expand=True)
        x = cx - rotated.width // 2
        y = cy - rotated.height // 2
        canvas.paste(rotated, (x, y), rotated)

    # BOTTOM — rotated 12 degrees clockwise, bottom-left
    # This is the key change: pants are angled, not vertical below top
    if zone_buckets["BOTTOM"]:
        img = zone_buckets["BOTTOM"][0]["img"]
        img = _ss(img, 0.48, 0.58)
        _paste_rotated(canvas, img, int(cw * 0.38), int(ch * 0.62), 12)

    # FULL (dress) — slight angle, fills center
    if zone_buckets["FULL"]:
        img = zone_buckets["FULL"][0]["img"]
        img = _ss(img, 0.55, 0.75)
        _paste_rotated(canvas, img, int(cw * 0.48), int(ch * 0.48), -5)

    # TOP — slight counter-rotation (-8 deg), center-right, overlapping bottom
    if zone_buckets["TOP"]:
        img = zone_buckets["TOP"][0]["img"]
        img = _ss(img, 0.55, 0.48)
        top_cy = int(ch * 0.34) if zone_buckets["BOTTOM"] else int(ch * 0.42)
        _paste_rotated(canvas, img, int(cw * 0.55), top_cy, -8)

    # OUTER — over top, angled the other way
    if zone_buckets["OUTER"]:
        img = zone_buckets["OUTER"][0]["img"]
        img = _ss(img, 0.52, 0.48)
        _paste_rotated(canvas, img, int(cw * 0.52), int(ch * 0.36), -5)

    # FEET — bottom center, small, no rotation (grounding element)
    if zone_buckets["FEET"]:
        img = zone_buckets["FEET"][0]["img"]
        img = _ss(img, 0.18, 0.18)
        _paste_centered(canvas, img, int(cw * 0.58), int(ch * 0.88))

    # BAG — bottom-right
    if zone_buckets["BAG"]:
        img = zone_buckets["BAG"][0]["img"]
        img = _ss(img, 0.15, 0.16)
        _paste_centered(canvas, img, int(cw * 0.82), int(ch * 0.82))

    # HAT — top-right, slight tilt
    if zone_buckets["HAT"]:
        img = zone_buckets["HAT"][0]["img"]
        img = _ss(img, 0.22, 0.20)
        _paste_rotated(canvas, img, int(cw * 0.78), int(ch * 0.15), 8)

    # SIDE_ACCENT — Image 7 distribution: top-left and mid-right
    if zone_buckets["SIDE_ACCENT"]:
        accent_placements = [
            (0.15, 0.15, -10),   # top-left, slight angle
            (0.85, 0.50, 5),     # mid-right, slight angle
        ]
        for i, entry in enumerate(zone_buckets["SIDE_ACCENT"][:2]):
            img = entry["img"]
            img = _ss(img, 0.10, 0.12)
            px, py, angle = accent_placements[i]
            _paste_rotated(canvas, img, int(cw * px), int(ch * py), angle)

    return _canvas_to_bytes(canvas)


def make_synthetic_item(
    category: str,
    color: Tuple[int, int, int] = (100, 100, 100),
    subcategory: str = "",
    width: int = 400,
    height: int = 500,
) -> Dict:
    """Create a synthetic clothing item for testing compact collage layouts.

    Generates a simple colored silhouette shaped roughly like the category.
    """
    # Approximate shapes per category
    shapes = {
        "top":         (400, 350),
        "pants":       (300, 500),
        "shoes":       (250, 150),
        "dress":       (350, 600),
        "outerwear":   (420, 380),
        "accessories": (150, 150),
        "bag":         (200, 250),
        "shorts":      (300, 250),
        "skirt":       (300, 350),
    }
    w, h = shapes.get(category, (width, height))

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    # Draw a rounded rectangle-ish shape
    from PIL import ImageDraw
    draw = ImageDraw.Draw(img)
    margin = 15
    r = 20  # corner radius
    fill = (*color, 230)
    draw.rounded_rectangle(
        [margin, margin, w - margin, h - margin],
        radius=r,
        fill=fill,
    )

    # Add category label
    try:
        from PIL import ImageFont
        font = ImageFont.load_default()
        label = subcategory.upper() if subcategory else category.upper()
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text(((w - tw) // 2, (h - th) // 2), label, fill=(255, 255, 255, 200), font=font)
    except Exception:
        pass

    # Convert to bytes
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return {
        "image_data": buf.getvalue(),
        "category": category,
        "subcategory": subcategory,
    }
