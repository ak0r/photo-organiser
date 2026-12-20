"""Walk a folder, group files into bundles, read metadata, cache the catalog.

A bundle is every file in one folder that shares a base name once media and
sidecar extensions are removed: IMG_1.CR2 + IMG_1.JPG + IMG_1.xmp, or a Live
Photo's HEIC + MOV, or a Takeout IMG_1.jpg + IMG_1.jpg.json. A bundle always
moves as one unit.

The catalog and every plan live in a state folder outside the photos, so a scan
never writes into the folder it reads.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

from . import metadata as md

STRIP_EXT = md.PHOTO_EXT | md.VIDEO_EXT | md.SIDECAR_EXT


def state_dir(root: Path) -> Path:
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"]) / "photo-organiser"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "photo-organiser"
    key = hashlib.sha1(str(root.resolve()).lower().encode()).hexdigest()[:10]
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in root.resolve().name)[:40] or "root"
    d = base / f"{safe}-{key}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def bundle_key(name: str) -> str:
    stem = name
    while True:
        p = Path(stem)
        if p.suffix.lower() in STRIP_EXT and p.stem:
            stem = p.stem
        else:
            return stem.lower()


def walk(root: Path, skip_dirs: list[str]) -> list[Path]:
    skip = {s.lower() for s in skip_dirs}
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in skip]
        for f in filenames:
            if f.startswith("."):
                continue
            files.append(Path(dirpath) / f)
    return files


def immich_marker(root: Path) -> Path | None:
    """Immich writes a `.immich` file into the folders it manages."""
    for p in [root, *root.resolve().parents][:6]:
        if (p / ".immich").exists():
            return p / ".immich"
    return None


def scan(root: Path, cfg: dict, progress=None) -> dict:
    from .config import parse_offset
    home_offset = parse_offset(cfg["home"].get("utc_offset"))
    files = walk(root, cfg["layout"]["skip_dirs"])
    media = [f for f in files if md.kind_of(f) in ("photo", "video")]
    use_exiftool = md.exiftool_available()
    raw = md.read_exiftool(media) if use_exiftool and media else {}

    items = []
    for n, f in enumerate(media, 1):
        kind = md.kind_of(f)
        meta = md.from_exiftool(raw[str(f)], kind) if str(f) in raw else {}
        if "taken" not in meta or (kind == "photo" and "lat" not in meta and "make" not in meta):
            extra = md.from_pillow(f) if kind == "photo" else md.from_ffprobe(f)
            for k, v in extra.items():
                meta.setdefault(k, v)
        rec = md.finalize(f, kind, meta, home_offset)
        rec["rel"] = f.relative_to(root).as_posix()
        rec["name"] = f.name
        rec["bundle"] = f"{f.parent.relative_to(root).as_posix()}/{bundle_key(f.name)}"
        rec["source"] = source_of(rec.get("make"), cfg)
        items.append(rec)
        if progress and n % 200 == 0:
            progress(n, len(media))

    # A RAW (or any file) without its own date borrows it from a dated bundle partner.
    rank = {"exif": 0, "exif-utc": 1, "filename": 2, "mtime": 3}
    best: dict[str, dict] = {}
    for i in items:
        b = best.get(i["bundle"])
        if b is None or rank.get(i["date_source"], 9) < rank.get(b["date_source"], 9):
            best[i["bundle"]] = i
    for i in items:
        b = best[i["bundle"]]
        if b is not i and rank.get(i["date_source"], 9) > rank.get(b["date_source"], 9):
            for k in ("ts", "local", "offset", "tz_assumed", "lat", "lon", "make", "model"):
                if b.get(k) is not None or k in ("ts", "local", "offset", "tz_assumed"):
                    i[k] = b.get(k)
            i["date_source"] = b["date_source"]
            i["date_from_bundle"] = True
            i["source"] = b["source"]

    # Videos store UTC. Show them in the time zone of the nearest photo (within 12 h)
    # that recorded one, so a video filmed abroad lands on the right local day.
    import bisect
    from datetime import datetime, timedelta, timezone
    anchors = sorted((i["ts"], i["offset"]) for i in items
                     if i["kind"] == "photo" and not i["tz_assumed"] and i["offset"] is not None)
    keys = [a[0] for a in anchors]
    for i in items:
        if i["date_source"] != "exif-utc" or not anchors:
            continue
        k = bisect.bisect_left(keys, i["ts"])
        near = [anchors[j] for j in (k - 1, k) if 0 <= j < len(anchors)]
        ts, off = min(near, key=lambda a: abs(a[0] - i["ts"]))
        if abs(ts - i["ts"]) <= 12 * 3600:
            local = datetime.fromtimestamp(i["ts"], timezone.utc) + timedelta(minutes=off)
            i.update(local=local.replace(tzinfo=None).isoformat(timespec="seconds"), offset=off, tz_assumed=False,
                     offset_from="nearest photo")

    # Sidecars and other companions join the bundle of a media file.
    by_bundle: dict[str, list[str]] = {}
    for f in files:
        if md.kind_of(f) == "sidecar" or (md.kind_of(f) == "other" and f.suffix):
            key = f"{f.parent.relative_to(root).as_posix()}/{bundle_key(f.name)}"
            by_bundle.setdefault(key, []).append(f.relative_to(root).as_posix())
    media_bundles = {i["bundle"] for i in items}
    companions = {k: v for k, v in by_bundle.items() if k in media_bundles}
    loose = sorted(p for k, v in by_bundle.items() if k not in media_bundles for p in v)

    catalog = {
        "root": str(root.resolve()),
        "scanned_at": time.time(),
        "reader": "exiftool" if use_exiftool else "pillow/ffprobe",
        "items": items,
        "companions": companions,
        "loose_files": loose,
    }
    (state_dir(root) / "catalog.json").write_text(json.dumps(catalog, indent=1), encoding="utf-8")
    return catalog


def save(root: Path, catalog: dict) -> None:
    (state_dir(root) / "catalog.json").write_text(json.dumps(catalog, indent=1), encoding="utf-8")


def load(root: Path) -> dict | None:
    p = state_dir(root) / "catalog.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def source_of(make: str | None, cfg: dict) -> str:
    m = (make or "").lower()
    if m:
        # Phone makes first, so "sony mobile" wins over the camera make "sony".
        if any(k in m for k in cfg["sources"]["phone_makes"]):
            return "phone"
        if any(k in m for k in cfg["sources"]["camera_makes"]):
            return "camera"
    return cfg["sources"]["default"]


def summary(catalog: dict) -> dict:
    items = catalog["items"]
    photos = sum(1 for i in items if i["kind"] == "photo")
    videos = len(items) - photos
    dated = [i for i in items if i["date_source"] in ("exif", "exif-utc")]
    by_src: dict[str, int] = {}
    for i in items:
        by_src[i["date_source"]] = by_src.get(i["date_source"], 0) + 1
    locals_ = sorted(i["local"] for i in items if i["date_source"] != "mtime")
    return {
        "photos": photos,
        "videos": videos,
        "date_sources": by_src,
        "with_gps": sum(1 for i in items if i.get("lat") is not None),
        "sources": {s: sum(1 for i in items if i["source"] == s) for s in sorted({i["source"] for i in items})},
        "from": locals_[0][:10] if locals_ else None,
        "to": locals_[-1][:10] if locals_ else None,
        "reliable_dates": len(dated),
        "bundles": len({i["bundle"] for i in items}),
        "loose_files": len(catalog.get("loose_files", [])),
        "reader": catalog.get("reader"),
    }
