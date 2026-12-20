---
name: photos
description: "Organises and culls a folder of photos and videos, plain or inside an Immich library: finds trips from GPS and time zones, files photos into a year/event layout (plain folders only), and builds a Keep / Maybe / Set aside review page per run covering duplicates, similar shots, bursts, blurry and badly exposed photos. Writes Immich ratings/tags only on approval, never creates albums unless asked, never deletes. Triggers: /photos, organise my photos, sort these photos, cull, pick the best photos, find my trips, clean up duplicates, blurry photos, burst shots, review page, import this SD card."
---

# /photos: organise a photo folder

The person points you at a folder. You find what's there, build a review page
of Keep / Maybe / Set aside with a reason for each photo, propose events, and
(for plain folders) file photos into their layout once they approve. Talk
plainly and briefly. Use the script's numbers; never estimate.

## Hard rules

- **No albums, ever, unless the person asks for a specific album by name.** Not
  per place, not per day, not per event. Don't offer them either. In Immich an
  album can make its storage template move files.
- **Plan, show, wait, apply.** Nothing changes (files, ratings, tags) without a
  clear yes to exactly what you showed.
- **Never delete.** Rejects go to `_to_delete/` or `_review/`, or get a low
  rating or a tag. The person deletes.
- **In an Immich library, never move files.** Read-only analysis; results go
  out only as ratings or tags.
- **Real numbers only**, from the script's output. **Private:** no uploading,
  no publishing the page or catalog, no long file lists in chat.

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
| `review <folder> build` | Keep / Maybe / Set aside per photo; writes a new run with its page | no |
| `review <folder> list` | Runs and their page paths | no |
| `review <folder> sheets [--only keep]` | Numbered contact sheets for a visual pass | no |
| `review <folder> mark --as maybe --nums 3,17 [--reason ...]` | Changes decisions in the latest run | no |
| `review <folder> import <file>` | Reads the decisions the page exported | no |
| `review <folder> apply --ratings --tags --yes` | Immich: writes ratings and/or `cull/*` tags | **Immich** |
| `review <folder> apply --xmp --yes` / `--move --yes` | Folder: rating sidecars, or a plan moving Set aside to `_review/set-aside/` | **yes** |

The catalog, events, plans and review runs live in a state folder outside the
photos. Only `apply`, `undo` and `review apply` change anything.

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

- **Yes:** use `--backend immich`. It reads the files read-only and matches
  them to Immich assets by path, so it needs `[immich.path_map]` in the config
  (local folder = path inside Immich, e.g. `"D:/media" = "/data/library/amit"`)
  and an API key in `IMMICH_API_KEY`. If either is missing, show the config
  draft and ask. Moves are refused in this mode; skip step 5.
- **No:** use `--backend folder`.

If another app catalogues this folder (Lightroom, digiKam, Apple Photos), say
that moving files will break that app's links and ask before planning moves.

### 2. Scan

`scan`, then tell them in two or three lines: how many photos and videos, the
date range, how many have GPS, how many are undated, phone vs camera.

### 3. Cull: the review page (the main output)

Run `clean`, then `review build`. Report the counts in one line (Keep / Maybe /
Set aside, and what wasn't analysed), and give the page path so they can open
it. Each photo has a decision and a one-line reason; similar shots and bursts
are grouped, and each group's best frame is the Keep.

Blur is measured per region (the sharpest part counts, so bokeh passes) and
compared with the rest of that day; exposure flags mostly black or blown-out
frames. These are suggestions. If they want a closer look, offer the **visual
pass**: `review sheets --only keep`, look at each sheet yourself (Read the
image), judge composition and light, and move weak ones to Maybe with `review
mark --as maybe --nums ... --reason "..."` — say how many you changed and why.
It takes a while on big sets, so it's their call.

When they've been through the page, they click **Export decisions**; import the
file with `review import`, then offer the output that fits:

- **Immich:** `review apply --ratings` (Keep 4, Maybe 3, Set aside 1 stars by
  default) and/or `--tags` (`cull/keep`, `cull/maybe`, `cull/set-aside`).
  They then filter by rating or tag in Immich. Say plainly what will be written
  to how many assets, and wait for a yes.
- **Folder:** `--xmp` writes a rating sidecar (`photo.jpg.xmp`) next to each
  photo, which Immich and some editors read; `--move` builds a plan that moves
  Set aside into `_review/set-aside/` (show it, apply on yes, `undo` reverses).

Each run is kept; `review list` shows them. A new `build` is a new run.

### 3b. Folder cleanup by moving (plain folders only)

If they'd rather move rejects than rate them: `clean`, then ask which to turn
into a plan:

- **exact**: identical copies go to `_to_delete/duplicates/`. Safe, objective.
- **near**: resized or re-saved copies go to `_review/near-duplicates/`.
- **bursts**: all but the sharpest shot go to `_review/bursts/`.
- **blurry**: low-sharpness shots go to `_review/blurry/`. Expect false alarms
  (night shots, motion, shallow focus), so suggest a look first.

Build the plan with their choice, `show` it, and apply only after a clear yes
to that plan. Files that are part of a RAW+JPEG or Live Photo pair are held
back, not split. Nothing is deleted: `_to_delete/` and `_review/` are for them
to empty.

### 4. Events (plain folders; in Immich only if they ask)

`events`, then show the proposals as a short table: dates, counts, place, and
suggested name. In an Immich library these are information only: don't turn
them into albums unless they ask for that album by name. Then:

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

## More rules

- A new plan replaces the old one; re-show it before applying.
- **One folder at a time.** State is per folder; use the same path for scan,
  review, plan and apply.
- Videos aren't culled; say how many were skipped.
- If `apply` reports problems (a file vanished or a target appeared), say so
  plainly and offer to rescan and re-plan.
