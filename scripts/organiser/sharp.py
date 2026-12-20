"""Image measurements for culling: sharpness by region, exposure.

Sharpness is the variance of the Laplacian, measured per tile on a 1024 px
greyscale copy. A photo is as sharp as its sharpest region (the mean of the
best two tiles), so a portrait with a soft background still counts as sharp.
"""
from __future__ import annotations

import numpy as np


def measure(gray: np.ndarray, grid: int = 4) -> dict:
    """gray: 2-D float32 array. Returns sharp (tile-based), global and exposure figures."""
    h, w = gray.shape
    if h < 8 or w < 8:
        return {"sharp": None, "global": None, "dark": 0.0, "bright": 0.0}
    lap = 4 * gray[1:-1, 1:-1] - gray[:-2, 1:-1] - gray[2:, 1:-1] - gray[1:-1, :-2] - gray[1:-1, 2:]
    th, tw = lap.shape[0] // grid, lap.shape[1] // grid
    tiles = sorted((float(lap[r * th:(r + 1) * th, c * tw:(c + 1) * tw].var())
                    for r in range(grid) for c in range(grid)), reverse=True)
    return {
        "sharp": round((tiles[0] + tiles[1]) / 2, 1),
        "global": round(float(lap.var()), 1),
        "dark": round(float((gray < 10).mean()), 3),
        "bright": round(float((gray > 245).mean()), 3),
    }


def to_gray(img, size: int = 1024) -> np.ndarray:
    g = img.convert("L")
    g.thumbnail((size, size))
    return np.asarray(g, dtype=np.float32)
