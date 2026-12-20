# photo-organiser

A Claude Code plugin for sorting out a folder of photos and videos. Point it at
a phone backup, an SD card dump or an old archive, and type `/photos`.

It works out where your trips were, from GPS and from the time zone your phone
or camera recorded. It finds exact copies, resized copies, burst sequences and
blurry shots. Then it shows you a plan for filing everything into a year and
event layout, and moves files only after you say yes.

```
2026/
├── 2026-03/originals/phone/            everyday photos, by month
├── 2026-04-japan/originals/phone/      a trip, named by you
└── 2026-04-japan/originals/camera/     RAW + JPEG + .xmp stay together
```

## What it won't do

- It never deletes anything. Duplicates go to `_to_delete/` and doubtful shots
  to `_review/`; you empty those yourself.
- It never moves a file without showing you first. Every change is a plan you
  can read before it runs, and `undo` puts the last run back.
- It never makes up a place. If a trip has no location data, Claude asks you
  what it was.
- It doesn't send your photos anywhere. Scanning runs on your machine, and
  Claude only sees the summary: counts, dates and folder names.

## Install

You need [Claude Code](https://claude.com/claude-code) and
[uv](https://docs.astral.sh/uv/). [ExifTool](https://exiftool.org) is optional
but strongly recommended: without it, dates and places for videos, HEIC and RAW
files are patchy.

```
/plugin marketplace add ak0r/photo-organiser
/plugin install photo-organiser@photo-organiser
```

On first use, Claude asks where home is and writes a small config file (see
[`config.example.toml`](config.example.toml)). Days away from home are what
become trips.

## Use

```
/photos ~/Pictures/phone-backup
/photos D:\media\inbox\sd-card     (file into D:\media, leave the card as it is)
```

Claude walks through it with you: scan, clean up, confirm trips, file. You can
also run the script yourself:

```bash
uv run scripts/photos.py scan   ~/Pictures/phone-backup --backend folder
uv run scripts/photos.py events ~/Pictures/phone-backup
uv run scripts/photos.py events ~/Pictures/phone-backup confirm 2026-04-06_2026-04-16 --name 2026-04-japan
uv run scripts/photos.py clean  ~/Pictures/phone-backup --plan exact
uv run scripts/photos.py plan   ~/Pictures/phone-backup
uv run scripts/photos.py show   ~/Pictures/phone-backup
uv run scripts/photos.py apply  ~/Pictures/phone-backup --yes
uv run scripts/photos.py undo   ~/Pictures/phone-backup --yes
```

## How trips are found

Each photo votes. GPS farther from home than `radius_km` says "away"; so does
a recorded UTC offset that differs from home's. A day is away when away votes
win, and a run of away days is a trip (one quiet day in the middle doesn't
split it). Place names come from an offline GeoNames lookup.

Two cases it can't see: a trip inside your home time zone with location turned
off, and two neighbouring countries on the same clock when GPS is missing. Add
those yourself with `events add`.

## Immich and Lightroom

When you run `/photos`, Claude asks whether the folder is part of an
[Immich](https://immich.app) library. If it is, the folder backend stays out:
moving files behind Immich's back breaks its database. An Immich backend that
files photos through albums and Immich's own storage template is planned.

The same goes for any app that catalogues files by path (Lightroom, digiKam):
file photos before you import them there.

## Layout

The default is `{yyyy}/{folder}/originals/{source}/{filename}`, where `{folder}`
is the event name or the month, and `{source}` is `phone` or `camera` (from the
EXIF make). Change `[layout]` in your config to use your own.

## Testing

`tests/make_sample.py` builds a folder of synthetic photos with real EXIF: a
home month, a Japan trip with a RAW pair, a burst and a video, a Goa trip, an
exact copy, a resized copy, a blurry shot and an undated file.

```bash
python tests/make_sample.py /tmp/sample
```

## Licence

MIT. See [LICENSE](LICENSE).
