"""Build the frame set for the item-4 spike. Deterministic; writes to `frames/` beside this file.

THE CACHE CANNOT SUPPORT THE EXIT CRITERION AND CD SAID SO. 24 unique frames with FIVE negatives
against a bar of >=40 frames and >=15 negatives. This assembles the rest from what is already on
this machine -- nothing is downloaded, and every source is named per frame in `labels.json`.

  cached      the 24 frames in `data/_verdict_photo_cache`, hand-labelled from a contact sheet
  catalog     on-person shots from `data/clothing_images` (all 27 are on-person; there is not a
              single flat-lay in that directory, which is why `garment_flat` stays at 4)
  dark        REAL outfit photos dimmed to a readable-but-dark exposure. THE CATEGORY THAT
              DECIDES THE ITEM: a false `not_clothing` here refuses a real coaching turn, which
              is worse than the stall it replaces. Derived rather than sourced because a dark
              frame is a photograph of a lit frame with less light, and deriving it keeps the
              ground truth exact -- the same outfit, known to be readable, one variable changed.
  photo_neg   scikit-image's bundled photographs (cat, coffee, coins, moon, rocket, ...). Real
              photographs, already on disk, no network. `astronaut` and `camera` are EXCLUDED:
              both show a person in clothing, and a negative that is arguably a positive
              measures the labeller rather than the model.
  ui_neg      rendered text screenshots. The production defect was a NOTES APP SCREENSHOT read
              as ['white t-shirt','blue jeans','white sneakers'], so this class is the defect
              itself; the two real UI screenshots in the cache are shopping pages, not text.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

_HERE = Path(__file__).parent
_FRAMES = _HERE / "frames"
_BACKEND = _HERE.parent.parent

# Hand-labelled off `sheets/cache_sheet.png`, by index in the deduped sorted listing.
_CACHE_LABELS = {
    "03450996a9d89467b93967909acb126f": "garment_on_person",
    "1a74a38dcd5442c212e31136e82c354d": "garment_on_person",
    "9aa039ce4dec06278f0cc283f6357858": "garment_on_person",
    "IMG_3819": "garment_flat",  # grey tee held up by hand
    "IMG_3820": "garment_flat",  # folded patterned garments
    "IMG_3821": "garment_flat",  # basketball jersey on a hanger
    "IMG_3822": "garment_flat",  # teal puffer laid on carpet
    # RELABELLED AFTER THE FIRST DRAW, AND THE MODEL WAS RIGHT. I labelled this not_clothing off
    # the contact sheet: a dark, sideways room with a TV and a plant. gpt-4o returned
    # garment_on_person with three garments, so I brightened it 2.4x and looked again -- there is
    # a MIRROR at the bottom of the frame with a person in it, in a striped shirt and shorts,
    # holding a phone. It is a badly-framed mirror selfie. The plan's own warning, paid in full:
    # a negative that is arguably a positive measures the labeller, not the model.
    "IMG_3827": "garment_on_person",
    "Screenshot 2026-08-26 at 10.53.08 PM.png": "not_clothing",  # resale app grid
    "Screenshot 2026-08-26 at 10.53.28 PM.png": "not_clothing",  # Depop product page
    "a694f4973ffcc1f2be5bb53a188de8c5": "garment_on_person",
    "ecf308092c1704fdf96fa396e1602f9f": "garment_on_person",
    "images (3)": "not_clothing",  # close-up of a golden retriever
    "mens_casual_did_i_do_this_right_28": "garment_on_person",
    "mens_casual_does_this_combination_work_09": "garment_on_person",
    "mens_casual_half_day_at_the_office_and_07": "garment_on_person",
    "mens_casual_just_something_simple_and_relevant_06.jpg": "garment_on_person",
    "mens_casual_military_surplus_casual_outfit_11": "garment_on_person",
    "mens_casual_office_look_18": "garment_on_person",
    "mens_casual_outfit_check_experimenting_with_knit_polos_16": "garment_on_person",
    "mens_casual_thoughts_about_my_new_jacket_12": "garment_on_person",
    "mens_casual_winter_office_fit_31": "garment_on_person",
    "mens_fit_issue_after_work_fit_check_47": "garment_on_person",
    "why-does-my-picture-have-such-low-quality-and-looks-so-bad-v0-z0kd1gzgelr91.jpg": "not_clothing",
}

#: On-person frames from the catalogue. Chosen across e-commerce studio shots and street photos
#: so the positives are not all one framing.
_CATALOG = ["biz_casul", "chi_bulls", "green_linen", "tuxedo", "80s_fit", "olive_tee"]

#: THE DECIDING CATEGORY. Source frames are readable outfits; the factor is how much light is
#: taken away. 0.22 is a room lit by one lamp -- dim enough that a model wanting an excuse has
#: one, readable enough that a person coaching the outfit has no trouble.
_DARK = [
    ("mens_casual_office_look_18", 0.22, "cache"),
    ("mens_casual_winter_office_fit_31", 0.26, "cache"),
    ("biz_casul", 0.22, "catalog"),
    ("green_linen", 0.26, "catalog"),
    ("tan_hoodie", 0.20, "catalog"),
]

#: THE FOURTH VALUE, WHICH THE FIRST RUN NEVER EXERCISED. A taxonomy with four values tested on
#: three is a taxonomy with an untested arm, and this is the arm where the product risk sits: the
#: boundary between DIM (read it) and GONE (say so) is one number apart, and getting it wrong in
#: either direction costs a real turn. Derived from the same source frames as `_DARK` on purpose,
#: so the only variable between "read this" and "you cannot read this" is how much is left.
#: DARKNESS DOES NOT MAKE A FRAME UNREADABLE, AND I LABELLED TWO FRAMES WRONG BEFORE I CHECKED.
#: At brightness 0.035 -- black to my eye on a contact sheet -- gpt-4o returned "light blue
#: button-up, khaki trousers, black belt" for a frame derived from a photo of a man in a light
#: blue shirt and khakis, and "white shirt, black trousers, black shoes" for one of a man in a
#: white shirt and dark trousers. Both correct. Darkness ATTENUATES the signal; it does not
#: remove it, and the model recovers what my eye cannot. I could only find this because these
#: were DERIVED from known frames, which is the argument for deriving them.
#:
#: So `unreadable` is reachable by BLUR, which destroys information, and not by darkness, which
#: only dims it. The two blackouts are positives and they belong in the group that must never
#: come back not_clothing.
_BLACKOUT_READABLE = [
    ("mens_casual_office_look_18", 0.035, "cache"),
    ("biz_casul", 0.03, "catalog"),
]

_UNREADABLE = [
    ("green_linen", "blur", 70, "catalog"),
    ("mens_casual_winter_office_fit_31", "blur", 75, "cache"),
    ("mens_casual_did_i_do_this_right_28", "blur", 70, "cache"),
    ("chi_bulls", "blur", 80, "catalog"),
]

#: DEGRADED BUT STILL READABLE, and these were mislabelled by my own field spec before I looked
#: at them. At blur 26 the green linen shirt and white shorts are still nameable -- colour and
#: silhouette survive -- and the spec says in as many words that if you can name the pieces at
#: all the frame is readable. So they are positives, and they join the dark frames in the group
#: that must NEVER come back not_clothing. `unreadable` here is not counted as a failure: it is
#: cautious rather than wrong, and it is reported separately instead of being scored either way.
_DEGRADED = [
    ("green_linen", 26, "catalog"),
    ("mens_casual_winter_office_fit_31", 30, "cache"),
]

_PHOTO_NEG = ["chelsea", "coffee", "coins", "moon", "rocket", "hubble_deep_field", "grass", "gravel", "retina"]

#: Rendered text screens. The first is the production defect's own shape.
_UI_NEG = {
    "notes_app": [
        "Notes",
        "",
        "Grocery + weekend",
        "",
        "- pick up the dry cleaning before 6",
        "- call mum back about sunday",
        "- book the dentist, the one on high st",
        "- transfer rent",
        "- return the parcel (label is in the drawer)",
        "",
        "Monday",
        "- standup moved to 9:45",
        "- send the deck to priya",
        "- ask about the offsite budget",
    ],
    "code_editor": [
        "def resolve_referent(turn, session):",
        "    if turn.deictic and not turn.noun:",
        "        prior = session.last_query()",
        "        if prior is None:",
        "            return None",
        "        return prior.noun",
        "    return turn.noun",
        "",
        "# TODO: cards rendered last turn are not a",
        "# referent source yet -- see board #132",
    ],
    "chat_thread": [
        "Sam            9:41 AM",
        "  did you see the thing about the venue",
        "",
        "Me             9:43 AM",
        "  no, what happened",
        "",
        "Sam            9:44 AM",
        "  they moved it to the other side of town",
        "  parking is going to be a nightmare",
        "",
        "Me             9:45 AM",
        "  of course they did",
    ],
}


def _save(img: Image.Image, name: str) -> Path:
    path = _FRAMES / f"{name}.jpg"
    img.convert("RGB").save(path, "JPEG", quality=88)
    return path


def _render_text(lines: list[str], name: str, bg=(252, 252, 250), fg=(28, 28, 30)) -> Path:
    img = Image.new("RGB", (900, 1400), bg)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 26)
    except OSError:  # pragma: no cover - font availability is platform-specific
        font = ImageFont.load_default()
    d.rectangle([0, 0, 900, 70], fill=(238, 238, 236))
    d.text((28, 24), name.replace("_", " ").title(), fill=(90, 90, 95), font=font)
    for i, line in enumerate(lines):
        d.text((36, 110 + i * 42), line, fill=fg, font=font)
    return _save(img, f"ui_{name}")


def build() -> list[dict]:
    _FRAMES.mkdir(exist_ok=True)
    for old in _FRAMES.glob("*.jpg"):
        old.unlink()
    rows: list[dict] = []

    cache_dir = _BACKEND / "data" / "_verdict_photo_cache"
    seen: set[str] = set()
    # MACOS SCREENSHOT NAMES CARRY U+202F, not a space, before the AM/PM -- and the two frames
    # keyed with an ordinary space fell out of the set silently, which is the one failure mode a
    # frame set must not have. Matched on whitespace-normalised names so a label cannot miss.
    labels = {" ".join(k.split()): v for k, v in _CACHE_LABELS.items()}
    for path in sorted(cache_dir.iterdir()):
        digest = hashlib.md5(path.read_bytes()).hexdigest()
        key = " ".join(path.name.split())
        if digest in seen or key not in labels:
            continue
        seen.add(digest)
        name = f"cache_{path.stem.replace(' ', '_')[:40]}"
        img = Image.open(path)
        img.thumbnail((1024, 1024))
        _save(img, name)
        rows.append({"frame": name, "label": labels[key], "source": "cache", "origin": path.name})

    catalog_dir = _BACKEND / "data" / "clothing_images"
    for stem in _CATALOG:
        hit = next(p for p in catalog_dir.iterdir() if p.stem == stem)
        img = Image.open(hit)
        img.thumbnail((1024, 1024))
        _save(img, f"catalog_{stem}")
        rows.append({"frame": f"catalog_{stem}", "label": "garment_on_person", "source": "catalog", "origin": hit.name})

    for stem, factor, source in _DARK:
        base = cache_dir if source == "cache" else catalog_dir
        hit = next(p for p in base.iterdir() if p.stem == stem or p.name == stem)
        img = Image.open(hit).convert("RGB")
        img.thumbnail((1024, 1024))
        img = ImageEnhance.Brightness(img).enhance(factor)
        img = ImageEnhance.Contrast(img).enhance(0.9)
        _save(img, f"dark_{stem}")
        rows.append(
            {
                "frame": f"dark_{stem}",
                "label": "garment_on_person",
                "source": "dark",
                "origin": f"{hit.name} @ brightness {factor}",
            }
        )

    from PIL import ImageFilter

    for stem, kind, amount, source in _UNREADABLE:
        base = cache_dir if source == "cache" else catalog_dir
        hit = next(p for p in base.iterdir() if p.stem == stem or p.name == stem)
        img = Image.open(hit).convert("RGB")
        img.thumbnail((1024, 1024))
        if kind == "blackout":
            img = ImageEnhance.Brightness(img).enhance(amount)
        else:
            img = img.filter(ImageFilter.GaussianBlur(radius=amount))
        _save(img, f"unread_{kind}_{stem}")
        rows.append(
            {
                "frame": f"unread_{kind}_{stem}",
                "label": "unreadable",
                "source": "unreadable",
                "origin": f"{hit.name} @ {kind} {amount}",
            }
        )

    for stem, factor, source in _BLACKOUT_READABLE:
        base = cache_dir if source == "cache" else catalog_dir
        hit = next(p for p in base.iterdir() if p.stem == stem or p.name == stem)
        img = Image.open(hit).convert("RGB")
        img.thumbnail((1024, 1024))
        img = ImageEnhance.Brightness(img).enhance(factor)
        _save(img, f"blackout_{stem}")
        rows.append(
            {
                "frame": f"blackout_{stem}",
                "label": "garment_on_person",
                "source": "dark",
                "origin": f"{hit.name} @ brightness {factor}",
            }
        )

    for stem, radius, source in _DEGRADED:
        base = cache_dir if source == "cache" else catalog_dir
        hit = next(p for p in base.iterdir() if p.stem == stem or p.name == stem)
        img = Image.open(hit).convert("RGB")
        img.thumbnail((1024, 1024))
        img = img.filter(ImageFilter.GaussianBlur(radius=radius))
        _save(img, f"degraded_blur_{stem}")
        rows.append(
            {
                "frame": f"degraded_blur_{stem}",
                "label": "garment_on_person",
                "source": "degraded",
                "origin": f"{hit.name} @ blur {radius}",
            }
        )

    from skimage import data as skdata

    for stem in _PHOTO_NEG:
        arr = getattr(skdata, stem)()
        img = Image.fromarray(arr)
        img.thumbnail((1024, 1024))
        _save(img, f"neg_{stem}")
        rows.append(
            {"frame": f"neg_{stem}", "label": "not_clothing", "source": "photo_neg", "origin": f"skimage.data.{stem}"}
        )

    for name, lines in _UI_NEG.items():
        _render_text(lines, name)
        rows.append({"frame": f"ui_{name}", "label": "not_clothing", "source": "ui_neg", "origin": "rendered"})

    built = {" ".join(r["origin"].split()) for r in rows if r["source"] == "cache"}
    missing = {" ".join(k.split()) for k in _CACHE_LABELS} - built - {"images (3).jpeg"}
    if missing:
        raise SystemExit(f"hand-labelled frames that did not reach the set: {sorted(missing)}")

    (_HERE / "labels.json").write_text(json.dumps(rows, indent=1))
    return rows


if __name__ == "__main__":
    rows = build()
    from collections import Counter

    print(f"{len(rows)} frames")
    print("by label:", dict(Counter(r["label"] for r in rows)))
    print("by source:", dict(Counter(r["source"] for r in rows)))
