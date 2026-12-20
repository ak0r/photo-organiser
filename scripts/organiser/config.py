"""Settings: built-in defaults, overridden by the user's config.toml.

Config file location (first match wins):
  --config PATH
  $PHOTO_ORGANISER_CONFIG
  Windows: %APPDATA%/photo-organiser/config.toml
  else:    $XDG_CONFIG_HOME/photo-organiser/config.toml (~/.config/...)
"""
from __future__ import annotations

import copy
import os
import re
import sys
import tomllib
from pathlib import Path

DEFAULTS: dict = {
    "home": {
        # Where "home" is. Days away from here become trip candidates.
        "name": "",
        "latitude": None,
        "longitude": None,
        "radius_km": 60,
        # UTC offset at home, e.g. "+05:30". Used when a photo has no offset of its own.
        "utc_offset": "",
        # Optional two-letter code, e.g. "IN". Otherwise looked up from the home coordinates.
        "country_code": "",
    },
    "layout": {
        # Where a file goes, relative to the target root.
        # {folder} is the event folder (e.g. 2026-04-japan) or the month folder (2026-04).
        "pattern": "{yyyy}/{folder}/originals/{source}/{filename}",
        "month_folder": "{yyyy}-{mm}",
        # Event names must match this, e.g. 2026-04-japan.
        "event_name_regex": r"^\d{4}-\d{2}-[a-z0-9]+(-[a-z0-9]+)*$",
        # Folders the organiser never scans or moves files out of.
        "skip_dirs": ["_to_delete", "_review", "exports", "archive", "@eaDir", "#recycle"],
    },
    "sources": {
        # EXIF Make (lower case, substring match) decides {source}.
        "phone_makes": ["samsung", "google", "apple", "oneplus", "xiaomi", "redmi", "poco",
                        "oppo", "vivo", "realme", "motorola", "nokia", "huawei", "honor",
                        "nothing", "asus", "sony mobile", "lge", "htc", "infinix", "tecno"],
        "camera_makes": ["canon", "nikon", "sony", "fujifilm", "olympus", "om digital",
                         "panasonic", "leica", "pentax", "ricoh", "sigma", "hasselblad",
                         "dji", "gopro", "insta360"],
        # When the make is missing or unknown.
        "default": "phone",
    },
    "events": {
        "max_gap_days": 1,      # a day without travel signals inside a trip does not split it
        "min_items": 10,        # smaller runs are still listed, marked "small"
    },
    "clean": {
        "near_duplicate_distance": 4,   # dHash bits (0-64); lower = stricter
        "burst_gap_seconds": 1.5,
        "burst_min": 3,
        "blur_threshold": 25.0,         # tile sharpness (best two tiles, 1024 px greyscale)
        "soft_ratio": 0.5,              # softer than this share of the day's median = "soft"
        "maybe_ratio": 0.85,            # within a group, this close to the pick = Maybe, else Set aside
    },
    "review": {
        "thumb_size": 360,
        # Immich ratings written by `review apply --ratings` (1-5, or -1 for rejected).
        "ratings": {"keep": 4, "maybe": 3, "set_aside": 1},
        "tag_prefix": "cull",
    },
    "immich": {
        "url": "http://localhost:2283",
        "web_url": "",                  # what your browser uses, if different (e.g. the ts.net address)
        "api_key_env": "IMMICH_API_KEY",
        "path_map": {},                 # local folder -> path inside Immich
    },
}


def config_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("PHOTO_ORGANISER_CONFIG")
    if env:
        return Path(env).expanduser()
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "photo-organiser" / "config.toml"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "photo-organiser" / "config.toml"


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(explicit: str | None = None) -> dict:
    path = config_path(explicit)
    cfg = copy.deepcopy(DEFAULTS)
    if path.exists():
        with path.open("rb") as fh:
            cfg = _merge(cfg, tomllib.load(fh))
    cfg["_path"] = str(path)
    cfg["_exists"] = path.exists()
    return cfg


_OFFSET = re.compile(r"^([+-])(\d{1,2}):?(\d{2})$")


def parse_offset(text: str | None) -> int | None:
    """'+05:30' -> 330 (minutes). None/'' -> None."""
    if not text:
        return None
    m = _OFFSET.match(text.strip())
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    return sign * (int(m.group(2)) * 60 + int(m.group(3)))


def home_ready(cfg: dict) -> list[str]:
    """What is missing before trips can be detected."""
    h = cfg["home"]
    missing = []
    if h.get("latitude") is None or h.get("longitude") is None:
        missing.append("home.latitude / home.longitude")
    if parse_offset(h.get("utc_offset")) is None:
        missing.append("home.utc_offset (e.g. \"+05:30\")")
    return missing
