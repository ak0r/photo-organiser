"""Immich backend: read-only analysis, writes only ratings and tags.

The photo files are read from disk (read-only) for dates, sharpness and
similarity, and matched to Immich assets by path, so the review page can link
to each photo in Immich and `review apply` can set ratings or tags there.

Files in an Immich library are never moved, renamed or deleted by this tool:
Immich owns them. `plan`/`apply` refuse to run on an Immich scan.

Path mapping, in the config (local folder -> path Immich sees in its container):

    [immich.path_map]
    "D:/media"         = "/data/library/amit"
    "D:/media/exports" = "/external/exports"
"""
from __future__ import annotations

from pathlib import Path

from ..immich_api import Client, ImmichError


class NotReady(RuntimeError):
    pass


def _norm(p: str) -> str:
    return p.replace("\\", "/").rstrip("/").lower()


def immich_prefix(root: Path, cfg: dict) -> str:
    pm = (cfg.get("immich") or {}).get("path_map") or {}
    if not pm:
        raise NotReady("Immich mode needs [immich.path_map] in the config: which local folder is which path "
                       "inside Immich, e.g. \"D:/media\" = \"/data/library/amit\".")
    local_orig = str(root.resolve()).replace("\\", "/").rstrip("/")
    local = local_orig.lower()
    best = None
    for src, dst in pm.items():
        keys = {_norm(src)}
        p = Path(src).expanduser()
        if p.exists():
            keys.add(_norm(str(p.resolve())))
        for k in keys:
            if (local == k or local.startswith(k + "/")) and (best is None or len(k) > len(best[0])):
                best = (k, dst.rstrip("/"))
    if not best:
        raise NotReady(f"{root} isn't under any folder in [immich.path_map]. Add the mapping for it first.")
    rest = local_orig[len(best[0]):].lstrip("/")
    return f"{best[1]}/{rest}".rstrip("/")


def attach(catalog: dict, cfg: dict, progress=None) -> dict:
    """Match catalog items to Immich assets. Adds immich_* fields; returns a summary."""
    root = Path(catalog["root"])
    prefix = immich_prefix(root, cfg)
    client = Client(cfg)
    version = client.version()
    assets = client.assets_under(prefix + "/", progress=progress)
    by_path = {a["originalPath"].lower(): a for a in assets}
    matched = 0
    for i in catalog["items"]:
        a = by_path.pop(f"{prefix}/{i['rel']}".lower(), None)
        if not a:
            continue
        matched += 1
        ex = a.get("exifInfo") or {}
        i.update(immich_id=a["id"], immich_checksum=a.get("checksum"), immich_duplicate=a.get("duplicateId"),
                 immich_rating=ex.get("rating"), immich_favorite=a.get("isFavorite"),
                 immich_stack=(a.get("stack") or {}).get("id"), immich_url=client.photo_url(a["id"]))
    catalog["backend"] = "immich"
    catalog["immich"] = {"url": client.url, "version": version, "prefix": prefix, "assets": len(assets),
                         "matched": matched, "only_in_immich": len(by_path),
                         "only_on_disk": len(catalog["items"]) - matched}
    return catalog["immich"]


def refuse_moves():
    raise NotReady("This folder was scanned as part of an Immich library. Files there are never moved: "
                   "Immich owns them. Use `review` and `review apply` (ratings or tags) instead.")


__all__ = ["attach", "immich_prefix", "refuse_moves", "NotReady", "ImmichError"]
