---
name: photos
description: "Organises a folder of photos and videos: finds trips and events from GPS and time zones, files everything into a year/event folder layout, and cleans up exact duplicates, near-duplicates, bursts and blurry shots. Works on any folder (phone backup, SD card dump, old archive). Shows every plan before acting, never deletes, and can undo. Triggers: /photos, organise my photos, sort these photos, find my trips, clean up duplicates, blurry photos, burst shots, file these into folders, import this SD card."
---

# /photos: organise a photo folder

The person points you at a folder. You find what's there, propose events and a
cleanup, and file the photos into their layout once they approve. Talk plainly
and briefly. Use the script's numbers; never estimate.

## The script

Everything runs through one script in this plugin:

```bash
uv run <plugin>/scripts/photos.py <command> ...      # <plugin> = two folders up from this SKILL.md
```

Add `--json` when you need to read results yourself. Commands:

| Command | What it does | Changes files? |
|---|---|---|
| `config` | Shows the config file, home, layout, and which readers are installed | no |
| `scan <folder> --backend folder` | Reads dates, places and cameras into a catalog | no |
| `events <folder>` | Detects trips and lists them with saved decisions | no |
| `events <folder> confirm <id> [--name 2026-04-japan]` / `ignore <id>` / `remove <id>` | Records the person's decision | no |
| `events <folder> add --name N --from YYYY-MM-DD --to YYYY-MM-DD` | An event the detector can't see | no |
| `clean <folder>` | Duplicates, near-duplicates, bursts, blurry: report | no |
| `clean <folder> --plan exact,near,bursts,blurry` | Turns the chosen parts into a plan | no |
| `plan <folder> [--target DIR] [--copy] [--include-undated]` | Plans filing into the layout | no |
| `show <folder> [--limit N]` | Shows the current plan | no |
| `apply <folder> --yes` | Carries out the current plan | **yes** |
| `undo <folder> --yes` | Puts back everything the last apply moved | **yes** |

The catalog, events and plans live in a state folder outside the photos. Only
`apply` and `undo` touch the photo folder.

## The flow

### 0. First run

Run `config`. If home is missing, ask where home is (city) and its time zone,
then show the person this draft for their config file (the path `config`
printed) and write it only after they say yes:

```toml
[home]
name = "Pune"
latitude = 18.5204
longitude = 73.8567
radius_km = 60
utc_offset = "+05:30"
country_code = "IN"
```

If `config` reports `exiftool no`, say once that dates and places of videos,
HEIC and RAW files are much better with ExifTool installed (`sudo apt install
libimage-exiftool-perl`, `brew install exiftool`, or `winget install
OliverBetz.ExifTool`), and carry on without it if they prefer.

### 1. Ask which backend, every time

Ask: **"Is this folder part of your Immich library?"** Always ask, even if you
think you know. You may add a hint ("this path is inside D:\media, which looks
like your Immich library"), but their answer decides.

- **Yes:** the Immich backend isn't built yet. Say so, and do not use the
  folder backend there: moving files behind Immich's back breaks its database.
  Point them to Immich's own albums and Storage Template Migration.
- **No:** use `--backend folder`.

If another app catalogues this folder (Lightroom, digiKam, Apple Photos), say
that moving files will break that app's links and ask before planning moves.

### 2. Scan

`scan`, then tell them in two or three lines: how many photos and videos, the
date range, how many have GPS, how many are undated, phone vs camera.

### 3. Clean up (offer it; it's their choice)

`clean`, then report the four counts. Ask which to turn into a plan:

- **exact**: identical copies go to `_to_delete/duplicates/`. Safe, objective.
- **near**: resized or re-saved copies go to `_review/near-duplicates/`.
- **bursts**: all but the sharpest shot go to `_review/bursts/`.
- **blurry**: low-sharpness shots go to `_review/blurry/`. Expect false alarms
  (night shots, motion, shallow focus), so suggest a look first.

Build the plan with their choice, `show` it, and apply only after a clear yes
to that plan. Files that are part of a RAW+JPEG or Live Photo pair are held
back, not split. Nothing is deleted: `_to_delete/` and `_review/` are for them
to empty.

### 4. Events

`events`, then show the proposals as a short table: dates, counts, place, and
suggested name. Then:

- Names follow `YYYY-MM-name`, lowercase with hyphens (`2026-04-japan`).
- **Never invent a place.** If an event has no location ("no location; clock
  at UTC+09:00"), ask what it was. If you know the clock offset matches one
  country, you may say "probably Japan?", but the name comes from them.
- Record their answers with `events ... confirm/ignore/add`.
- Say the weak spots once: a trip inside home's time zone with location off
  can't be detected; add it with `events add`.

### 5. File into the layout

`plan` (use `--target` and `--copy` for an SD card or a folder that should stay
as it is), then `show`. Tell them how many files go to how many folders, what
gets renamed to avoid a clash, what stays because it has no reliable date, and
which identical copies were found at the target. Apply only after a clear yes.

After `apply`, report what moved, mention empty folders left behind, and say
that `undo` puts everything back.

## Rules

- **Plan, show, wait, apply.** Nothing moves without a yes to the exact plan
  shown. A new plan replaces the old one; re-show it.
- **Never delete.** No `rm`, no emptying folders. Rejects go to `_to_delete/`
  or `_review/`, and the person deletes them.
- **Real numbers only**, from the script's output.
- **Private.** Don't upload the catalog or photos anywhere, don't publish them
  as an artifact, and don't paste long file lists; summarise.
- **One folder at a time.** The state is per folder; use the same folder path
  for scan, plan and apply.
- If `apply` reports problems (a file vanished or a target appeared), say so
  plainly and offer to rescan and re-plan.
