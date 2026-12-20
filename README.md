# photo-organiser

A Claude Code plugin for culling and sorting photos. Point it at a phone
backup, an SD card dump, an old archive or a folder inside your
[Immich](https://immich.app) library, and type `/photos`.

Each run gives you a review page in your browser, with every photo marked Keep,
Maybe or Set aside and a one-line reason. Similar shots and bursts are grouped,
and the best frame of each group is the Keep. Blur is judged by the sharpest
part of the picture, so a portrait with a soft background still counts as
sharp. You change whatever you disagree with, export your decisions, and Claude
applies them.

For plain folders it can also work out where your trips were, from GPS and the
time zone your camera recorded, and file everything into a year and event
layout:

```
2026/
├── 2026-03/originals/phone/            everyday photos, by month
├── 2026-04-japan/originals/phone/      a trip, named by you
└── 2026-04-japan/originals/camera/     RAW + JPEG + .xmp stay together
```

## What it won't do

- Delete anything. Rejects get a low rating, a tag, or a move to `_review/`,
  and you delete them yourself.
- Change anything without showing you first. Every move is a plan you read
  before it runs, and `undo` puts the last run back.
- Create albums, unless you ask for one by name.
- Move files inside an Immich library. There it only reads, and writes ratings
  or tags after you approve.
- Make up a place. If a trip has no location data, Claude asks you what it was.
- Send your photos anywhere. Scanning and the review page stay on your machine,
  and Claude sees counts, dates and folder names. If you ask for the optional
  visual pass, Claude looks at contact sheets of thumbnails.

## Install

You need [Claude Code](https://claude.com/claude-code) and
[uv](https://docs.astral.sh/uv/). [ExifTool](https://exiftool.org) is optional
but recommended: without it, dates and places for videos, HEIC and RAW files
are patchy.

```
/plugin marketplace add ak0r/photo-organiser
/plugin install photo-organiser@photo-organiser
```

On first use Claude asks where home is and writes a small config file (see
[`config.example.toml`](config.example.toml)).

## Use

```
/photos D:\media\inbox\sd-card
/photos ~/Pictures/phone-backup
```

Claude asks whether the folder is part of an Immich library, then walks you
through it. You can also run the script yourself:

```bash
uv run scripts/photos.py scan   <folder> --backend folder   # or --backend immich
uv run scripts/photos.py clean  <folder>
uv run scripts/photos.py review <folder> build              # prints the page path
uv run scripts/photos.py review <folder> import review-<run>.json
uv run scripts/photos.py review <folder> apply --ratings --tags --yes   # Immich
uv run scripts/photos.py review <folder> apply --xmp --yes              # folder
uv run scripts/photos.py events <folder>
uv run scripts/photos.py plan   <folder> && uv run scripts/photos.py show <folder>
uv run scripts/photos.py apply  <folder> --yes
uv run scripts/photos.py undo   <folder> --yes
```

## Immich

Folders in an Immich library are read from disk (read-only) and matched to
Immich assets by path. The review page then links each photo to its Immich
page, and decisions can go back as ratings (Keep 4, Maybe 3, Set aside 1 by
default) or tags (`cull/keep`, `cull/maybe`, `cull/set-aside`). Immich's own
duplicate groups are used alongside the plugin's checks.

It needs an API key in `IMMICH_API_KEY`, and a path map in the config saying
which local folder is which path inside Immich:

```toml
[immich.path_map]
"D:/media" = "/data/library/amit"
```

The key only needs to read assets and write ratings and tags. Leave delete
permissions off.

## How trips are found

Each photo votes. GPS farther from home than `radius_km` says "away", and so
does a recorded UTC offset that differs from home's. A day is away when away
votes win, and a run of away days is a trip (one quiet day in the middle doesn't
split it). Place names come from an offline GeoNames lookup.

It can't see a trip inside your home time zone with location turned off, or
tell two neighbouring countries on the same clock apart when GPS is missing.
Add those yourself with `events add`.

## Lightroom and other catalogues

Apps that track files by path (Lightroom, digiKam) lose track of files that
move, so file photos before you import them there. The `--xmp` option writes
`photo.jpg.xmp` rating sidecars, which Immich reads; Lightroom only reads
sidecars for RAW files.

## Testing

`tests/make_sample.py` builds a folder of synthetic photos with real EXIF: a
home month, a Japan trip with a RAW pair, a burst and a video, a Goa trip, an
exact copy, a resized copy, a blurry shot and an undated file.
`tests/fake_immich.py` serves a small stand-in for the Immich v4 API over that
folder, so the Immich mode can be tested without a server.

```bash
python tests/make_sample.py /tmp/sample
python tests/fake_immich.py /tmp/sample /data/library/amit/sample 2299
```

## Licence

MIT. See [LICENSE](LICENSE).
