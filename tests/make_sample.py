"""Build a synthetic photo folder for testing, with real EXIF.

  python tests/make_sample.py /tmp/sample

Home is Pune (+05:30). Contents:
  * everyday phone photos at home in March
  * a Japan trip in April: GPS + UTC+09:00, some with location off, a camera
    JPEG with a .CR2 and .xmp next to it, and a phone video
  * a Goa trip in November (same time zone, GPS only)
  * an exact duplicate in "WhatsApp Images", a resized near-duplicate,
    a 5-shot burst named 20260412_133234(0..4).jpg, one blurry photo,
    and one PNG with no date at all
"""
from __future__ import annotations

import random
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

PUNE = (18.5204, 73.8567)
TOKYO = (35.6762, 139.6503)
KYOTO = (35.0116, 135.7681)
GOA = (15.4909, 73.8278)


def _dms(v):
    v = abs(v)
    d = int(v)
    m = int((v - d) * 60)
    s = round(((v - d) * 60 - m) * 60, 2)
    return (d, m, s)


def picture(seed: int, size=(800, 600)) -> Image.Image:
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 255, (size[1] // 20, size[0] // 20, 3), dtype=np.uint8)
    img = Image.fromarray(base).resize(size, Image.Resampling.BICUBIC)
    noise = rng.integers(0, 40, (size[1], size[0], 3), dtype=np.uint8)
    return Image.fromarray(np.clip(np.asarray(img, dtype=np.int16) + noise - 20, 0, 255).astype(np.uint8))


def save(img: Image.Image, path: Path, when: datetime | None, offset: str | None, gps=None,
         make="samsung", model="SM-S918B"):
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    if make:
        exif[271], exif[272] = make, model
    if when:
        stamp = when.strftime("%Y:%m:%d %H:%M:%S")
        exif[306] = stamp
        ifd = exif.get_ifd(0x8769)
        ifd[36867] = stamp
        if offset:
            ifd[36881] = offset
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2] = ("N" if gps[0] >= 0 else "S"), _dms(gps[0])
        g[3], g[4] = ("E" if gps[1] >= 0 else "W"), _dms(gps[1])
    if path.suffix.lower() == ".png":
        img.save(path)
    else:
        img.save(path, exif=exif, quality=90)


def jitter(p, rng):
    return (p[0] + rng.uniform(-0.02, 0.02), p[1] + rng.uniform(-0.02, 0.02))


def main(out: Path):
    if out.exists():
        shutil.rmtree(out)
    rng = random.Random(7)
    cam = out / "DCIM" / "Camera"
    seed = 0

    # Everyday at home, March.
    for day in (10, 11, 12):
        for k in range(5):
            seed += 1
            t = datetime(2026, 3, day, 9 + k, 15, 0)
            save(picture(seed), cam / f"{t:%Y%m%d_%H%M%S}.jpg", t, "+05:30", jitter(PUNE, rng))

    # Japan, 6-16 April.
    for n, day in enumerate(range(6, 17)):
        place = TOKYO if day < 11 else KYOTO
        for k in range(4):
            seed += 1
            t = datetime(2026, 4, day, 8 + 2 * k, 5, 0)
            gps = jitter(place, rng) if (day, k) != (9, 0) and day != 13 else None   # 13 Apr: location off
            save(picture(seed), cam / f"{t:%Y%m%d_%H%M%S}.jpg", t, "+09:00", gps)
    # Camera JPEG + RAW + XMP in Japan.
    t = datetime(2026, 4, 12, 16, 40, 0)
    save(picture(999), out / "SD card" / "IMG_0042.JPG", t, "+09:00", None, make="Canon", model="Canon EOS R6")
    (out / "SD card" / "IMG_0042.CR2").write_bytes(b"fake raw " * 100)
    (out / "SD card" / "IMG_0042.xmp").write_text("<x:xmpmeta/>")
    # Burst in Kyoto.
    burst = picture(4242)
    for k in range(5):
        t = datetime(2026, 4, 12, 13, 32, 34) + timedelta(milliseconds=300 * k)
        frame = Image.fromarray(np.clip(np.asarray(burst, dtype=np.int16) + k * 3, 0, 255).astype(np.uint8))
        save(frame, cam / f"20260412_133234({k}).jpg", t, "+09:00", jitter(KYOTO, rng))
    # Video in Tokyo (UTC creation time + ISO 6709 location), if ffmpeg is around.
    if shutil.which("ffmpeg"):
        cam.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                        "-t", "1", "-metadata", "creation_time=2026-04-08T03:23:51Z",
                        "-metadata", "location=+35.6762+139.6503/", "-movflags", "+use_metadata_tags",
                        str(cam / "20260408_122351.mp4")], check=True)

    # Goa, 14-16 November.
    for day in (14, 15, 16):
        for k in range(4):
            seed += 1
            t = datetime(2026, 11, day, 10 + k, 0, 0)
            save(picture(seed), cam / f"{t:%Y%m%d_%H%M%S}.jpg", t, "+05:30", jitter(GOA, rng))

    # Exact duplicate (WhatsApp keeps no EXIF here, but bytes are equal).
    wa = out / "WhatsApp Images"
    wa.mkdir(parents=True)
    shutil.copy2(cam / "20260310_091500.jpg", wa / "IMG-20260310-WA0001.jpg")
    # Near duplicate: resized, re-saved copy.
    src = Image.open(cam / "20260311_101500.jpg")
    exif = src.getexif()
    src.resize((400, 300)).save(wa / "IMG-20260311-WA0002.jpg", exif=exif, quality=70)
    # Blurry.
    t = datetime(2026, 3, 12, 18, 0, 0)
    save(picture(31337).filter(ImageFilter.GaussianBlur(10)), cam / f"{t:%Y%m%d_%H%M%S}.jpg", t, "+05:30",
         jitter(PUNE, rng))
    # No date anywhere.
    save(picture(555), out / "misc" / "scan_of_something.png", None, None, make=None)
    print(f"sample written to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "sample"))
