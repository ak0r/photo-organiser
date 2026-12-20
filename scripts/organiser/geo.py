"""Distances and offline place names.

Place names come from `reverse_geocoder` (GeoNames data, bundled, offline) when
it is installed; country names from `pycountry`. Without them the organiser
still works, it just shows coordinates and asks you for names.
"""
from __future__ import annotations

import math
from functools import lru_cache


def km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


_RG = None


def geocoder_available() -> bool:
    global _RG
    if _RG is None:
        try:
            import reverse_geocoder  # type: ignore
            _RG = reverse_geocoder
        except Exception:
            _RG = False
    return bool(_RG)


def places(coords: list[tuple[float, float]]) -> list[dict]:
    """[(lat, lon)] -> [{'city','admin1','cc'}] (empty dicts without the geocoder)."""
    if not coords or not geocoder_available():
        return [{} for _ in coords]
    res = _RG.search(coords, mode=1, verbose=False)
    return [{"city": r.get("name"), "admin1": r.get("admin1"), "cc": r.get("cc")} for r in res]


@lru_cache(maxsize=512)
def country_name(cc: str | None) -> str | None:
    if not cc:
        return None
    try:
        import pycountry  # type: ignore
        c = pycountry.countries.get(alpha_2=cc.upper())
        if c:
            return getattr(c, "common_name", None) or c.name
    except Exception:
        pass
    return cc.upper()


def slug(text: str | None) -> str:
    out, dash = [], False
    for ch in (text or "").lower():
        if ch.isascii() and ch.isalnum():
            out.append(ch)
            dash = False
        elif not dash and out:
            out.append("-")
            dash = True
    return "".join(out).strip("-")
