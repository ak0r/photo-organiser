"""Read capture time, place and camera from media files.

Order of preference:
  1. ExifTool (best: photos, HEIC, RAW and videos) when `exiftool` is on PATH.
  2. Pillow EXIF for photos it can open (HEIC with pillow-heif installed).
  3. ffprobe tags for videos (creation_time, location).
  4. A date in the file name (20260412_165640.jpg, IMG-20240101-WA0001.jpg).
  5. File modification time, flagged as unreliable.

Nothing is written to the files.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".tif", ".tiff",
             ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2", ".srw", ".avif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".avi", ".mts", ".m2ts", ".webm"}
SIDECAR_EXT = {".xmp", ".aae", ".json"}
RAW_EXT = {".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2", ".srw"}


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PHOTO_EXT:
        return "photo"
    if ext in VIDEO_EXT:
        return "video"
    if ext in SIDECAR_EXT:
        return "sidecar"
    return "other"


# ---------------------------------------------------------------- helpers

def _parse_exif_dt(text) -> datetime | None:
    if not text or not isinstance(text, str):
        return None
    text = text.strip().replace("\x00", "")
    for fmt in ("%Y:%m:%d %H:%M:%S.%f", "%Y:%m:%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(text[:26].rstrip("Z"), fmt)
            if dt.year < 1990:      # 0000:00:00 and camera defaults
                return None
            return dt
        except ValueError:
            continue
    return None


def _offset_minutes(text) -> int | None:
    if not text or not isinstance(text, str):
        return None
    m = re.match(r"^\s*([+-])(\d{2}):?(\d{2})\s*$", text)
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    return sign * (int(m.group(2)) * 60 + int(m.group(3)))


_FN_DT = re.compile(r"(20\d{2}|19\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[ _T-]?(\d{2})[-_.:]?(\d{2})[-_.:]?(\d{2})")
_FN_D = re.compile(r"(?:IMG|VID|PXL|Screenshot|WhatsApp Image|WhatsApp Video)?[-_ ]?(20\d{2})[-_]?(\d{2})[-_]?(\d{2})")


def date_from_name(name: str) -> datetime | None:
    m = _FN_DT.search(name)
    if m:
        try:
            return datetime(*map(int, m.groups()))
        except ValueError:
            pass
    m = _FN_D.search(name)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, 0, 0)
        except ValueError:
            pass
    return None


def _to_float(v):
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def _iso6709(text: str):
    """'+35.6895+139.6917/' or '+35.6895+139.6917+012.3/' -> (lat, lon)."""
    m = re.match(r"^\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", text or "")
    if not m:
        return None, None
    return float(m.group(1)), float(m.group(2))


# ---------------------------------------------------------------- exiftool

EXIFTOOL_TAGS = ["-DateTimeOriginal", "-SubSecDateTimeOriginal", "-CreateDate", "-OffsetTimeOriginal",
                 "-OffsetTime", "-GPSLatitude", "-GPSLongitude", "-Make", "-Model",
                 "-ImageWidth", "-ImageHeight", "-Duration", "-MIMEType"]


def exiftool_available() -> bool:
    return shutil.which("exiftool") is not None


def read_exiftool(paths: list[Path], chunk: int = 400) -> dict[str, dict]:
    """Batch read. Returns {str(path): raw exiftool dict}."""
    out: dict[str, dict] = {}
    for i in range(0, len(paths), chunk):
        batch = [str(p) for p in paths[i:i + chunk]]
        cmd = ["exiftool", "-json", "-n", "-q", "-q", "-charset", "filename=utf8", *EXIFTOOL_TAGS, "-@", "-"]
        proc = subprocess.run(cmd, input="\n".join(batch), capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        if not proc.stdout.strip():
            continue
        try:
            for rec in json.loads(proc.stdout):
                out[str(Path(rec.get("SourceFile", "")))] = rec
        except json.JSONDecodeError:
            continue
    return out


def from_exiftool(rec: dict, kind: str) -> dict:
    meta: dict = {}
    if kind == "video":
        # QuickTime CreateDate is UTC by specification.
        dt = _parse_exif_dt(rec.get("CreateDate"))
        if dt:
            meta.update(taken=dt, offset=0, date_source="exif-utc")
    else:
        dt = _parse_exif_dt(rec.get("SubSecDateTimeOriginal")) or _parse_exif_dt(rec.get("DateTimeOriginal")) \
            or _parse_exif_dt(rec.get("CreateDate"))
        if dt:
            meta.update(taken=dt, offset=_offset_minutes(rec.get("OffsetTimeOriginal") or rec.get("OffsetTime")),
                        date_source="exif")
    lat, lon = _to_float(rec.get("GPSLatitude")), _to_float(rec.get("GPSLongitude"))
    if lat is not None and lon is not None and not (lat == 0 and lon == 0):
        meta.update(lat=lat, lon=lon)
    for src, dst in (("Make", "make"), ("Model", "model")):
        if rec.get(src):
            meta[dst] = str(rec[src]).strip()
    for src, dst in (("ImageWidth", "width"), ("ImageHeight", "height"), ("Duration", "duration")):
        v = _to_float(rec.get(src))
        if v is not None:
            meta[dst] = v
    return meta


# ---------------------------------------------------------------- Pillow

def _heif_ready() -> bool:
    try:
        import pillow_heif  # type: ignore
        pillow_heif.register_heif_opener()
        return True
    except Exception:
        return False


_HEIF = None


def open_image(path: Path, draft: int | None = None):
    """Pillow image or None. HEIC needs pillow-heif; RAW is not opened.
    draft: for JPEG, decode at reduced scale (fast) but at least this many pixels."""
    global _HEIF
    ext = path.suffix.lower()
    if ext in RAW_EXT:
        return None
    if ext in {".heic", ".heif", ".avif"}:
        if _HEIF is None:
            _HEIF = _heif_ready()
        if not _HEIF:
            return None
    try:
        from PIL import Image
        img = Image.open(path)
        if draft and img.format == "JPEG":
            img.draft("RGB", (draft, draft))
        img.load()
        from PIL import ImageOps
        return ImageOps.exif_transpose(img) if draft else img
    except Exception:
        return None


def _gps_coord(values, ref) -> float | None:
    try:
        d, m, s = (float(x) for x in values)
        v = d + m / 60 + s / 3600
        return -v if str(ref).upper() in ("S", "W") else v
    except Exception:
        return None


def from_pillow(path: Path) -> dict:
    meta: dict = {}
    img = open_image(path)
    if img is None:
        return meta
    try:
        meta.update(width=float(img.width), height=float(img.height))
        exif = img.getexif()
        if not exif:
            return meta
        ifd = exif.get_ifd(0x8769)
        dt = _parse_exif_dt(ifd.get(36867)) or _parse_exif_dt(exif.get(306))
        if dt:
            meta.update(taken=dt, offset=_offset_minutes(ifd.get(36881) or ifd.get(36880)), date_source="exif")
        if exif.get(271):
            meta["make"] = str(exif.get(271)).strip("\x00 ")
        if exif.get(272):
            meta["model"] = str(exif.get(272)).strip("\x00 ")
        gps = exif.get_ifd(0x8825)
        if gps and 2 in gps and 4 in gps:
            lat, lon = _gps_coord(gps[2], gps.get(1, "N")), _gps_coord(gps[4], gps.get(3, "E"))
            if lat is not None and lon is not None and not (lat == 0 and lon == 0):
                meta.update(lat=lat, lon=lon)
    finally:
        img.close()
    return meta


# ---------------------------------------------------------------- ffprobe

def from_ffprobe(path: Path) -> dict:
    if not shutil.which("ffprobe"):
        return {}
    try:
        proc = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format",
                               "-show_streams", str(path)], capture_output=True, text=True, timeout=30)
        data = json.loads(proc.stdout or "{}")
    except Exception:
        return {}
    meta: dict = {}
    tags = {k.lower(): v for k, v in (data.get("format", {}).get("tags") or {}).items()}
    ct = tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate")
    if ct:
        try:
            dt = datetime.fromisoformat(ct.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                off = int(dt.utcoffset().total_seconds() // 60)
                meta.update(taken=dt.replace(tzinfo=None), offset=off, date_source="exif-utc" if off == 0 else "exif")
            else:
                meta.update(taken=dt, offset=0, date_source="exif-utc")
            if meta["taken"].year < 1990:
                meta.pop("taken"), meta.pop("offset"), meta.pop("date_source")
        except ValueError:
            pass
    loc = tags.get("location") or tags.get("com.apple.quicktime.location.iso6709")
    lat, lon = _iso6709(loc) if loc else (None, None)
    if lat is not None and not (lat == 0 and lon == 0):
        meta.update(lat=lat, lon=lon)
    if tags.get("com.android.manufacturer") or tags.get("com.apple.quicktime.make"):
        meta["make"] = tags.get("com.android.manufacturer") or tags.get("com.apple.quicktime.make")
    if tags.get("com.android.model") or tags.get("com.apple.quicktime.model"):
        meta["model"] = tags.get("com.android.model") or tags.get("com.apple.quicktime.model")
    dur = _to_float(data.get("format", {}).get("duration"))
    if dur:
        meta["duration"] = dur
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and s.get("width"):
            meta.update(width=float(s["width"]), height=float(s["height"]))
            break
    return meta


# ---------------------------------------------------------------- assemble

def finalize(path: Path, kind: str, meta: dict, home_offset: int | None) -> dict:
    """Fill in fallbacks and compute the absolute timestamp."""
    st = path.stat()
    if "taken" not in meta:
        dt = date_from_name(path.name)
        if dt:
            meta.update(taken=dt, offset=None, date_source="filename")
        else:
            meta.update(taken=datetime.fromtimestamp(st.st_mtime), offset=None, date_source="mtime")
    taken: datetime = meta["taken"]
    offset = meta.get("offset")
    tz_assumed = False
    if offset is None:
        offset, tz_assumed = (home_offset if home_offset is not None else 0), True
    utc = taken - timedelta(minutes=offset)
    ts = utc.replace(tzinfo=timezone.utc).timestamp()
    local = taken
    if meta.get("date_source") == "exif-utc" and home_offset is not None:
        # Videos store UTC. Until an event says otherwise, show them in home time.
        local = taken + timedelta(minutes=home_offset)
        offset, tz_assumed = home_offset, True
    return {
        "kind": kind,
        "size": st.st_size,
        "mtime": st.st_mtime,
        "ts": ts,
        "local": local.isoformat(timespec="seconds"),
        "offset": offset,
        "tz_assumed": tz_assumed,
        "date_source": meta.get("date_source"),
        "lat": meta.get("lat"),
        "lon": meta.get("lon"),
        "make": meta.get("make"),
        "model": meta.get("model"),
        "width": meta.get("width"),
        "height": meta.get("height"),
        "duration": meta.get("duration"),
    }
