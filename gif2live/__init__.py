"""Add the necessary metadata to photo + video pair so Photos recognizes them as Live Photos when imported"""

from .pair import (
    is_live_photo_pair,
    live_id,
    make_live_photo,
    save_live_photo_pair_as_pvt,
)
from .still_image_time import (
    add_still_image_time_track,
    has_still_image_time_track,
    still_image_time,
)
from .version import __version__

__all__ = [
    "__version__",
    "add_still_image_time_track",
    "has_still_image_time_track",
    "is_live_photo_pair",
    "live_id",
    "make_live_photo",
    "save_live_photo_pair_as_pvt",
    "still_image_time",
]
