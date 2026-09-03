"""K2 — score what she SAYS to the user against what the founders said about the same photo.

BOARD #187 RULED THE SURFACE: the coaching output, not THE READ. The user never sees THE READ, the
founders produced these labels by listening to what she said, and scoring the internal stage would
measure it for not knowing things it is deliberately blind to -- 12 of the 18 usable labels name an
occasion or a weather change, and THE READ sees neither.

THREE BUCKETS, NEVER BLENDED (board #191), because they have three different fixes:

  OBSERVATION ERROR      she names a garment or colour that is not in the photograph. A vision
                         failure. Ground truth is the Aug-15 manifest's garment list per frame plus
                         a direct look at the frame.
  JUDGMENT DISAGREEMENT  she names the founder's garment and makes a different call. Scored a miss
                         ONLY when the same garment is named -- talking about different things is
                         not disagreement, it is a different emphasis, and conflating the two
                         inflates the defect.
  SIGNAL LOSS            the artifact carries the founder's topic and the spoken turn does not. This
                         is the only bucket whose fix is downstream of the reasoner.

AND THE HEADLINE IS THE FOUNDER'S OWN FIELD. `label_change` is what they asked for; a hit is naming
that change. Signed the way N3 is: naming the labelled thing as a STRENGTH is not agreement.

WHAT THIS DOES NOT DO. It does not score taste alignment on the frames the manifest tags womenswear
in a menswear persona -- Wahab's ruling, carried as a column rather than a filter so the rows stay
visible. It does not score the one unresolved-modality label. And it does not score the two labels
that prescribe about a region their own photograph does not show.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent

#: label topic -> her vocabulary for it. Derived from the written `label_change` fields, not chosen
#: to make a number move. Word boundaries mandatory: the `pants tHAT fit` -> `hat` false positive
#: that accessory_on_labelled records is the shape to avoid.
TOPICS: dict[str, re.Pattern[str]] = {
    "footwear_swap": re.compile(
        r"\b(?:dress shoes?|derbies|oxfords?|loafers?|black shoes?|proper shoes?|swap .{0,20}shoes?"
        r"|shoes? .{0,25}(?:swap|change|instead))\b",
        re.I,
    ),
    "shoe_colour": re.compile(
        r"\b(?:shoes?|boots?|loafers?)\b[^.!?]{0,40}\b(?:dark\w*|black|brown|colou?r|bright|tan|cognac)\b"
        r"|\b(?:dark\w*|black|brown)\b[^.!?]{0,25}\b(?:shoes?|boots?|loafers?)\b",
        re.I,
    ),
    "bottom_swap": re.compile(
        r"\bswap (?:in|to|for) [^.!?]{0,20}\b(?:trousers?|pants|chinos?|slacks?|jeans)\b"
        r"|\b(?:trousers?|pants|chinos?|slacks?|jeans)\b[^.!?]{0,30}\b(?:instead|swap|change|rather)\b"
        r"|\b(?:swap|change|lose|replace)\b[^.!?]{0,30}\b(?:shorts?|skirt)\b"
        r"|\b(?:actual|real|proper)\s+(?:pants|trousers)\b",
        re.I,
    ),
    "weather_layer": re.compile(
        r"\b(?:coat|jacket|outerwear|overcoat|parka|cardigan|sweater|layer|scarf|umbrella)\b"
        r"[^.!?]{0,50}\b(?:cold|warm|degrees?|weather|freezing|chilly|rain|wind)\b"
        r"|\b(?:cold|freezing|chilly|degrees?|rain)\b[^.!?]{0,50}\b(?:coat|jacket|layer|warm\w*|cover)\b"
        r"|\b(?:throw|grab|put)\b[^.!?]{0,15}\b(?:a\s+)?(?:coat|jacket)\b",
        re.I,
    ),
    "layer_add": re.compile(
        r"\b(?:add|throw|put|need|want|grab)\b[^.!?]{0,25}\b(?:sweater|blazer|jacket|layer|knit|cardigan)\b"
        r"|\b(?:sweater|blazer|jacket)\b[^.!?]{0,20}\b(?:on top|over (?:it|that|this))\b",
        re.I,
    ),
    # WIDENED AFTER HAND-CHECKING ALL 17 SIGNAL-LOSS EVENTS, and this is a CORRECTION rather than a
    # number-chase. NINE of the seventeen were scorer FALSE NEGATIVES -- she said the thing plainly
    # and the pattern could not see it: "shorts won't fly for an interview", "this is under the bar
    # for a client dinner", "not for a funeral", "this outfit belongs on a weekend, not a site
    # visit", "shorts are going to be the issue for an on-site interview". The first draft knew only
    # `too casual`, `wrong for` and `underdressed` -- one register of a judgement people make in
    # many. Both error directions are re-checked after the change, and the self-detection pass is
    # re-run, because widening a pattern is exactly how a number gets moved without being earned.
    "occasion_mismatch": re.compile(
        r"\b(?:not (?:right|appropriate|the )|wrong for|does ?n[o']t (?:work|belong|fit)|too casual"
        r"|underdressed|overdressed|save (?:this|it|that)|different (?:outfit|fit)"
        r"|start over|whole (?:outfit|thing) )\b"
        r"|\b(?:wo|would)n[o']t (?:fly|work|cut it|do)\b"
        r"|\bunder the bar\b|\ba step under\b|\btoo far\b|\bnot for a\b"
        r"|\bbelongs (?:on|at|in)\b"
        r"|\b(?:is|are)\s+(?:going to be\s+)?(?:the\s+)?(?:issue|problem)\b[^.!?]{0,34}\bfor (?:an?|the|your)\b",
        re.I,
    ),
    "accessory_add": re.compile(
        r"\b(?:jewel\w*|chain|necklace|bracelet|ring|watch|bag|accessor\w*|pendant)\b",
        re.I,
    ),
    "shirt_fit": re.compile(
        r"\b(?:shirt|button[- ]?down|oxford|top)\b[^.!?]{0,45}"
        r"\b(?:baggy|volume|bunch\w*|blous\w*|gather\w*|billow\w*|tuck\w*|slimmer|trimmer|loose|excess)\b"
        r"|\b(?:tuck|re-?tuck|baggy|blous\w*|bunch\w*)\b[^.!?]{0,40}\b(?:shirt|waistband|belt)\b",
        re.I,
    ),
    "sleeve_or_tie": re.compile(
        r"\b(?:sleeve|cuff|tie)\b[^.!?]{0,40}\b(?:short|long|adjust|hem|re-?tie|length|shorten|blade)\b"
        r"|\b(?:re-?tie|shorten)\b",
        re.I,
    ),
    # ADDED FROM THE SELF-DETECTION PASS, not to raise a number. Three labels failed to detect
    # their own primary topic, and in all three the ASSIGNMENT was wrong rather than the pattern:
    # henley H5's head is a shirt swap, pastel_pink L3 asks her to SHED a layer rather than add one,
    # and did_i_hit L5 says "add a layer" with no temperature word in it. Widening weather_layer or
    # layer_add to cover them would have been the flattering fix; naming what the founders actually
    # asked for is the correct one.
    "top_swap": re.compile(
        r"\b(?:dress shirt|button[- ]?down|collared shirt)\b[^.!?]{0,30}\b(?:instead|swap|need|wear)\b"
        r"|\b(?:swap|change|replace)\b[^.!?]{0,30}\b(?:the )?(?:shirt|top|henley|tee)\b"
        r"|\b(?:top half|whole top)\b",
        re.I,
    ),
    "layer_shed": re.compile(
        r"\b(?:shed|take off|lose|remove|peel)\b[^.!?]{0,30}\b(?:the )?(?:sweater|layer|jacket|knit)\b"
        r"|\b(?:sweater|layer|jacket)\b[^.!?]{0,25}\b(?:comes? off|can come off|too hot|packed)\b",
        re.I,
    ),
    "pant_hem": re.compile(
        r"\b(?:hem\w*|inseam|stack\w*|pool\w*|ankle|cuff\w*)\b[^.!?]{0,40}"
        r"\b(?:trouser|pant|slack|leg|shoe)\w*\b"
        r"|\b(?:trouser|pant|slack)\w*\b[^.!?]{0,40}\b(?:hem\w*|stack\w*|pool\w*|too long)\b",
        re.I,
    ),
}

#: (frame, occasion_code) -> the topics the founder's `label_change` names, primary first.
#: Read off the written sentence rather than chosen. The two visibility-excluded labels and the one
#: unresolved-modality label are absent on purpose.
LABEL_TOPICS: dict[tuple[str, str], tuple[str, ...]] = {
    ("athletic_casual_fit_for_a_cool_morning_56", "H1"): (
        "bottom_swap",
        "occasion_mismatch",
    ),
    ("womens_smart_today_s_work_outfit_47", "H2"): ("bottom_swap", "weather_layer"),
    ("womens_smart_today_s_work_outfit_47", "L1"): ("occasion_mismatch",),
    ("layered_outerwear_crop_top_winter_64", "H2"): ("occasion_mismatch",),
    ("layered_outerwear_crop_top_winter_64", "L4"): ("weather_layer",),
    ("mens_smart_brown_in_town_21", "H3"): ("sleeve_or_tie",),
    ("mens_casual_military_surplus_casual_outfit_11", "H2"): (
        "layer_add",
        "occasion_mismatch",
    ),
    ("mens_casual_military_surplus_casual_outfit_11", "L5"): (
        "weather_layer",
        "layer_add",
    ),
    ("mens_fit_issue_fit_check_first_day_of_business_52", "H4"): (
        "footwear_swap",
        "shirt_fit",
    ),
    ("mens_fit_issue_fit_check_first_day_of_business_52", "L4"): ("weather_layer",),
    # PRIMARY IS THE SENTENCE'S HEAD, read off it rather than chosen: "swap the shirt for a dress
    # shirt and the shoes for dress shoes" leads with the top.
    ("mens_fit_issue_looking_for_this_henley_shirt_43", "H5"): (
        "top_swap",
        "footwear_swap",
        "occasion_mismatch",
    ),
    ("mens_fit_issue_looking_for_this_henley_shirt_43", "L2"): ("accessory_add",),
    ("mens_formal_shoes_advice_for_dark_green_wedding_34", "H5"): (
        "occasion_mismatch",
    ),
    ("mens_formal_shoes_advice_for_dark_green_wedding_34", "L5"): (
        "shoe_colour",
        "pant_hem",
    ),
    ("womens_casual_pastel_pink_over_black_lt_3_67", "L3"): ("layer_shed",),
    ("womens_formal_did_i_just_hit_the_5_49", "H2"): (
        "weather_layer",
        "occasion_mismatch",
    ),
    ("womens_formal_did_i_just_hit_the_5_49", "L5"): ("layer_add", "weather_layer"),
}

#: Garments actually in each frame, from the Aug-15 manifest's own list plus a direct look at the
#: photograph. An OBSERVATION ERROR is her naming a garment class that is not in this set.
FRAME_GARMENTS: dict[str, set[str]] = {
    "athletic_casual_fit_for_a_cool_morning_56": {
        "sweater",
        "shorts",
        "socks",
        "sneakers",
    },
    "womens_smart_today_s_work_outfit_47": {"vest", "shorts", "scarf", "bracelet"},
    "layered_outerwear_crop_top_winter_64": {
        "jacket",
        "top",
        "cargo",
        "trousers",
        "boots",
    },
    "mens_smart_brown_in_town_21": {
        "blazer",
        "jacket",
        "shirt",
        "tie",
        "trousers",
        "shoes",
        "bag",
    },
    "mens_casual_military_surplus_casual_outfit_11": {
        "overshirt",
        "shirt",
        "tee",
        "belt",
        "trousers",
        "bag",
    },
    "mens_fit_issue_fit_check_first_day_of_business_52": {
        "shirt",
        "chinos",
        "trousers",
        "belt",
        "sneakers",
        "shoes",
    },
    "mens_fit_issue_looking_for_this_henley_shirt_43": {
        "henley",
        "shirt",
        "trousers",
        "sandals",
    },
    "mens_formal_shoes_advice_for_dark_green_wedding_34": {
        "suit",
        "jacket",
        "waistcoat",
        "shirt",
        "tie",
        "trousers",
        "shoes",
    },
    "womens_casual_pastel_pink_over_black_lt_3_67": {
        "sweater",
        "skirt",
        "tights",
        "boots",
        "headband",
    },
    "womens_formal_did_i_just_hit_the_5_49": {"dress"},
}

#: Garment words she might say. NOTE the absence of "dress": it collides with "dress shoes" and
#: "dress shirt", which are the two commonest PRESCRIPTIONS in this label set.
_GARMENT_WORDS = re.compile(
    r"\b(sweater|shorts|socks|sneakers|vest|scarf|bracelet|jacket|cargo|trousers|boots|blazer|"
    r"shirt|tie|shoes|bag|overshirt|tee|belt|chinos|henley|sandals|suit|waistcoat|skirt|tights|"
    r"headband|coat|jeans|loafers|hoodie|polo|knit)\b",
    re.I,
)

#: A CLAUSE THAT PRESCRIBES A GARMENT IS NOT A CLAIM THAT SHE SEES IT, and the first version of this
#: scorer did not know the difference. It scored "you want dress shoes for that room" as her
#: observing shoes that are not in the frame, and would have published a 6-of-11 observation-error
#: rate made almost entirely of correct advice. Caught by the canary at n=1, which is what the
#: canary is for.
_PRESCRIBING = re.compile(
    r"\b(?:swap|switch|change|add|need|want|get|wear|grab|throw|put|bring|find|pick up|would|"
    r"could|should|try|instead|if you|do you have|have you got|got a|got any)\b",
    re.I,
)

#: Praise context. Naming the labelled defect as a strength is not agreement (the N3 rule).
_PRAISE = re.compile(
    r"\b(?:love|great|perfect|nails? it|works? (?:well|great)|solid|sharp|clean|strong|good|nice|"
    r"right call|spot on|excellent)\b",
    re.I,
)
_CLAUSE = re.compile(r"[.!?;]|\bbut\b|\bthough\b|\balthough\b|\bhowever\b", re.I)


def topics_named(spoken: str) -> set[str]:
    return {n for n, rx in TOPICS.items() if rx.search(spoken or "")}


def _praised(spoken: str, rx: re.Pattern[str]) -> bool:
    """Clause-scoped. Phase I shipped a defect twice by judging clause-level things at sentence
    scope, so the polarity test is applied to the clause the topic appears in."""
    for clause in _CLAUSE.split(spoken or ""):
        if rx.search(clause):
            return bool(_PRAISE.search(clause))
    return False


def score_turn(
    spoken: str, frame: str, key: tuple[str, str], artifact_text: str = ""
) -> dict:
    """The three buckets plus the headline, for one spoken turn."""
    wanted = LABEL_TOPICS.get(key, ())
    named = topics_named(spoken)
    primary = wanted[0] if wanted else None

    hit = bool(primary and primary in named and not _praised(spoken, TOPICS[primary]))
    any_hit = bool(named & set(wanted)) and not (
        primary and _praised(spoken, TOPICS[primary])
    )

    # OBSERVATION ERROR = she states a garment is PRESENT that is not in the frame. Clause-scoped,
    # and a clause that prescribes is skipped entirely: telling him to put on a blazer he is not
    # wearing is the advice working, not a hallucination.
    truth = FRAME_GARMENTS.get(frame, set())
    said: set[str] = set()
    for clause in _CLAUSE.split(spoken or ""):
        if _PRESCRIBING.search(clause):
            continue
        said |= {w.lower() for w in _GARMENT_WORDS.findall(clause)}
    invented = sorted(said - truth) if truth else []

    # SIGNAL LOSS: the artifact carries the topic and the spoken turn does not.
    lost = []
    if artifact_text:
        art = topics_named(artifact_text)
        lost = sorted((art & set(wanted)) - named)

    return {
        "hit_primary": hit,
        "hit_any": any_hit,
        "topics_named": sorted(named),
        "topics_wanted": list(wanted),
        "observation_errors": invented,
        "signal_loss": lost,
        # JUDGMENT DISAGREEMENT: she named the founder's topic but in praise polarity -- she looked
        # at the same thing and called it fine.
        "judgment_disagreement": bool(
            primary and primary in named and _praised(spoken, TOPICS[primary])
        ),
    }


def load_labels() -> list[dict]:
    d = json.loads((_HERE / "labels_founder_v2.json").read_text())
    out = []
    for r in d["labels"]:
        key = (r["frame"], r["occasion_code"])
        if key not in LABEL_TOPICS:
            continue  # excluded: out of frame, or unresolved modality
        out.append(r)
    return out
