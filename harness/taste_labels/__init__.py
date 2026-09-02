"""S1 — the image-anchored taste protocol.

The scaffold only. Marcus writes the labels; nothing here generates one.
"""

from .build_sheet import (
    FRAMES,
    QUESTIONS,
    build,
    frame_id,
    inventory,
    resolve_cache_path,
)

__all__ = [
    "FRAMES",
    "QUESTIONS",
    "build",
    "frame_id",
    "inventory",
    "resolve_cache_path",
]
