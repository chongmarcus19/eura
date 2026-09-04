"""Content-aware fit classification for Mart product photography."""

from __future__ import annotations

from io import BytesIO
from statistics import pstdev

from PIL import Image, ImageStat


def classify_image_fit(image_bytes: bytes) -> str:
    """Classify an image as ``editorial``, ``studio``, or ``unknown``.

    Studio packshots generally have a flat neutral border; lifestyle/editorial
    photography carries texture or materially different colors into its edges.
    Only a confident editorial result should override the crop-safe client default.
    """
    try:
        with Image.open(BytesIO(image_bytes)) as source:
            source.thumbnail((128, 128))
            if source.mode in {"RGBA", "LA"}:
                alpha = source.getchannel("A")
                if ImageStat.Stat(alpha).mean[0] < 250:
                    return "studio"
            image = source.convert("RGB")
    except Exception:
        return "unknown"

    width, height = image.size
    if width < 8 or height < 8:
        return "unknown"

    band = max(1, min(width, height) // 12)
    side_length = max(1, height - band * 2)
    # Flatten the four border strips into one compact image for stable statistics.
    strips = [
        image.crop((0, 0, width, band)),
        image.crop((0, height - band, width, height)),
        image.crop((0, band, band, height - band)).resize((side_length, band)),
        image.crop((width - band, band, width, height - band)).resize(
            (side_length, band)
        ),
    ]
    edge = Image.new("RGB", (sum(strip.width for strip in strips), band))
    x = 0
    for strip in strips:
        edge.paste(strip, (x, 0))
        x += strip.width
    luminance = list(edge.convert("L").get_flattened_data())
    luminance_spread = pstdev(luminance) if len(luminance) > 1 else 0
    edge_stats = ImageStat.Stat(edge)
    channel_spread = max(edge_stats.stddev)
    mean_luminance = ImageStat.Stat(edge.convert("L")).mean[0]
    mean_channel_range = max(edge_stats.mean) - min(edge_stats.mean)

    corner = max(2, min(width, height) // 10)
    corner_luminance = [
        ImageStat.Stat(image.crop(box).convert("L")).mean[0]
        for box in (
            (0, 0, corner, corner),
            (width - corner, 0, width, corner),
            (0, height - corner, corner, height),
            (width - corner, height - corner, width, height),
        )
    ]
    corner_range = max(corner_luminance) - min(corner_luminance)

    # Edge-only analysis fails when a long product (especially a shoe) touches
    # the left and right sides of an otherwise white packshot. Measure the whole
    # frame as a second signal: a majority of bright, low-chroma pixels is strong
    # evidence of a studio canvas even when the object interrupts the border.
    pixels = list(image.get_flattened_data())
    bright_neutral_pixels = sum(
        1
        for red, green, blue in pixels
        if (red + green + blue) / 3 >= 180 and max(red, green, blue) - min(red, green, blue) <= 32
    )
    bright_neutral_fraction = bright_neutral_pixels / len(pixels)

    if bright_neutral_fraction >= 0.52:
        return "studio"

    if luminance_spread >= 32 or channel_spread >= 38 or corner_range >= 48:
        return "editorial"
    # Only a confidently light, neutral, uniform edge earns containment. A dark
    # or colored flat backdrop is still editorial photography and should fill.
    if (
        mean_luminance >= 165
        and mean_channel_range <= 20
        and luminance_spread <= 18
        and channel_spread <= 22
        and corner_range <= 24
    ):
        return "studio"
    return "unknown"
