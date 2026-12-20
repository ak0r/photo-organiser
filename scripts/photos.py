# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pillow>=10",
#   "numpy>=1.24",
#   "pillow-heif>=0.16",
#   "reverse_geocoder>=1.5",
#   "pycountry>=23",
# ]
# ///
"""photo-organiser command line. Claude runs this; you can too.

  uv run scripts/photos.py config
  uv run scripts/photos.py scan    <folder> --backend folder|immich    # immich: read-only
  uv run scripts/photos.py events  <folder>                       # detect and list
  uv run scripts/photos.py events  <folder> confirm <id> [--name 2026-04-japan]
  uv run scripts/photos.py events  <folder> ignore <id>
  uv run scripts/photos.py events  <folder> add --name 2026-11-sinhagad --from 2026-11-09 --to 2026-11-09
  uv run scripts/photos.py clean   <folder>                       # report only
  uv run scripts/photos.py clean   <folder> --plan exact,blurry   # turn parts of it into a plan
  uv run scripts/photos.py plan    <folder> [--target D:/media] [--copy] [--include-undated]
  uv run scripts/photos.py show    <folder>                       # the current plan
  uv run scripts/photos.py apply   <folder> --yes
  uv run scripts/photos.py undo    <folder> --yes
  uv run scripts/photos.py review  <folder> build                     # Keep/Maybe/Set aside page
  uv run scripts/photos.py review  <folder> list | sheets [--only keep] | mark --as maybe --nums 3,17
  uv run scripts/photos.py review  <folder> import <exported.json>
  uv run scripts/photos.py review  <folder> apply --ratings --tags --yes      # Immich
  uv run scripts/photos.py review  <folder> apply --xmp|--move --yes          # folder

Add --json to any command for machine-readable output.
Nothing in the photo folder changes until `apply --yes` or `review apply --yes`;
nothing is ever deleted. In an Immich library, files are never moved at all.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from organiser import __version__  # noqa: E402
from organiser import apply as applier  # noqa: E402
from organiser import catalog as cat  # noqa: E402
from organiser import clean as cleaner  # noqa: E402
from organiser import config as conf  # noqa: E402
from organiser import events as ev  # noqa: E402
from organiser import geo  # noqa: E402
from organiser import metadata as md  # noqa: E402
from organiser import plan as planner  # noqa: E402
from organiser import review as rv  # noqa: E402
from organiser.backends import immich  # noqa: E402
from organiser.immich_api import ImmichError  # noqa: E402


def out(args, data, text: str):
    if args.json:
        print(json.dumps(data, indent=1, default=str))
    else:
        print(text)


def need_catalog(root: Path) -> dict:
    c = cat.load(root)
    if c is None:
        sys.exit(f"No scan for {root} yet (or files changed since the last apply). Run: scan {root}")
    return c


def progress(n, total):
    print(f"  ... {n}" + (f"/{total}" if total else ""), file=sys.stderr)


# ---------------------------------------------------------------- commands

def cmd_config(args, cfg):
    missing = conf.home_ready(cfg)
    data = {
        "version": __version__,
        "config_file": cfg["_path"], "config_exists": cfg["_exists"],
        "home": cfg["home"], "home_missing": missing,
        "layout": cfg["layout"]["pattern"],
        "readers": {"exiftool": md.exiftool_available(), "ffprobe": bool(shutil.which("ffprobe")),
                    "heic": md._heif_ready(), "place_names": geo.geocoder_available()},
    }
    lines = [f"photo-organiser {__version__}",
             f"config: {cfg['_path']}" + ("" if cfg["_exists"] else "  (not created yet, using defaults)"),
             f"home: {cfg['home'].get('name') or '-'}  "
             f"{cfg['home'].get('latitude')}, {cfg['home'].get('longitude')}  UTC{cfg['home'].get('utc_offset') or '?'}",
             f"layout: {cfg['layout']['pattern']}",
             "readers: " + ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in data["readers"].items())]
    if missing:
        lines.append("missing before trips can be found: " + "; ".join(missing))
    out(args, data, "\n".join(lines))


def cmd_scan(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")
    marker = cat.immich_marker(root)
    if args.backend == "folder" and marker and not args.not_immich:
        sys.exit(f"{marker} says this folder is managed by Immich. The folder backend would move files "
                 f"behind Immich's back. Scan it with --backend immich (read-only) instead.")
    if args.backend == "immich":
        immich.immich_prefix(root, cfg)      # fail early on a missing path map
    c = cat.scan(root, cfg, progress=progress)
    if args.backend == "immich":
        info = immich.attach(c, cfg, progress=progress)
        cat.save(root, c)
    s = cat.summary(c)
    ds = s["date_sources"]
    text = [f"{root}",
            f"  {s['photos']} photos, {s['videos']} videos in {s['bundles']} bundles, {s['from']} to {s['to']}",
            f"  dates: {ds.get('exif', 0) + ds.get('exif-utc', 0)} from metadata, {ds.get('filename', 0)} from file names, "
            f"{ds.get('mtime', 0)} only from file time (undated)",
            f"  {s['with_gps']} with GPS;  sources: " + ", ".join(f"{k} {v}" for k, v in s["sources"].items()),
            f"  metadata read with {s['reader']}"]
    if s["loose_files"]:
        text.append(f"  {s['loose_files']} other files that belong to no photo (left alone)")
    if args.backend == "immich":
        text.append(f"  Immich {info['version']}: {info['matched']} matched to assets under {info['prefix']}; "
                    f"{info['only_on_disk']} only on disk, {info['only_in_immich']} only in Immich. Read-only: nothing will be moved.")
        s["immich"] = info
    out(args, {"root": str(root), "backend": args.backend, **s}, "\n".join(text))


def _event_line(e):
    name = e.get("name") or e.get("suggested_name") or "(needs a name)"
    rng = e["start"] if e["start"] == e["end"] else f"{e['start']} -> {e['end']}"
    counts = f"{e.get('photos', '?')} photos, {e.get('videos', '?')} videos" if "photos" in e else ""
    flags = [x for x in ("small" if e.get("small") else "", e["status"]) if x]
    return f"  [{e['id']}] {rng}  {counts}  {e.get('place') or ''}\n      -> {name}   ({', '.join(flags)})"


def cmd_events(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    if args.action == "confirm":
        if args.name and (err := ev.check_name(args.name, cfg)):
            sys.exit(err)
        e = ev.set_status(root, args.id, "confirmed", args.name)
        return out(args, e, f"confirmed {e['id']} as {e['name']}")
    if args.action == "ignore":
        e = ev.set_status(root, args.id, "ignored")
        return out(args, e, f"ignored {e['id']}")
    if args.action == "remove":
        ev.remove(root, args.id)
        return out(args, {"removed": args.id}, f"removed {args.id}")
    if args.action == "add":
        if err := ev.check_name(args.name, cfg):
            sys.exit(err)
        e = ev.add_manual(root, args.name, args.date_from, args.date_to, cfg)
        return out(args, e, f"added {e['name']} ({e['start']} -> {e['end']})")
    missing = conf.home_ready(cfg)
    if missing:
        sys.exit("Set home first in the config file: " + "; ".join(missing) + f"\n  ({cfg['_path']})")
    c = need_catalog(root)
    events = ev.merged(root, ev.detect(c, cfg))
    shown = [e for e in events if args.all or e["status"] != "ignored"]
    text = "\n".join(_event_line(e) for e in shown) or "  no trips found"
    out(args, {"events": shown, "place_names": geo.geocoder_available()},
        f"{len(shown)} events ({sum(e['status'] == 'confirmed' for e in shown)} confirmed)\n{text}")


def cmd_clean(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    c = need_catalog(root)
    report = cleaner.analyse(c, cfg, progress=progress)
    k = report["counts"]
    text = [f"analysed:         {k['analysed']} of {k['photos']} photos (videos are not analysed)",
            f"exact duplicates: {k['exact_groups']} groups, {k['exact_extra_files']} extra copies",
            f"similar shots:    {k['near_groups']} groups, {k['near_extra_files']} extra",
            f"bursts:           {k['bursts']} bursts, {k['burst_shots']} shots",
            f"blurry:           {k['blurry']} (tile sharpness below {cfg['clean']['blur_threshold']})",
            f"exposure:         {k['exposure']} mostly black or blown out",
            f"screenshots:      {k['screenshots']}"]
    if k["unreadable"]:
        text.append(f"not analysed:     {k['unreadable']} photos that can't be opened (RAW, or HEIC without pillow-heif)")
    text.append("Next: `review build` makes a Keep / Maybe / Set aside page from this.")
    data = {"counts": k}
    if args.plan:
        if c.get("backend") == "immich":
            immich.refuse_moves()
        include = {x.strip() for x in args.plan.split(",") if x.strip()}
        bad = include - {"exact", "near", "bursts", "blurry"}
        if bad:
            sys.exit(f"--plan takes exact, near, bursts, blurry (got {', '.join(sorted(bad))})")
        p = cleaner.build_plan(c, report, include)
        data["plan"] = p["summary"]
        text.append(f"\nplan: {p['summary']['files']} files to move ({', '.join(sorted(include))}). Review with `show`.")
        if p.get("held"):
            text.append(f"held back: {len(p['held'])} (part of RAW/JPEG or Live Photo pairs)")
    out(args, data, "\n".join(text))


def cmd_plan(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    c = need_catalog(root)
    if c.get("backend") == "immich":
        immich.refuse_moves()
    events = ev.load_saved(root)
    target = Path(args.target).expanduser() if args.target else None
    p = planner.build_sort(c, events, cfg, target, include_undated=args.include_undated, copy=args.copy)
    out(args, p["summary"] | {"undated": len(p["undated"]), "already_in_place": p["already_in_place"]},
        _plan_text(p, 0))


def _plan_text(p, limit):
    s = p["summary"]
    verb = "copy" if p.get("op") == "copy" else "move"
    lines = [f"{p['type']} plan: {verb} {s['files']} files into {len(s['folders'])} folders"
             + (f" ({s['renamed']} renamed to avoid clashes)" if s.get("renamed") else "")]
    for folder, n in list(s["folders"].items())[:40]:
        lines.append(f"  {n:6d}  {folder}")
    if len(s["folders"]) > 40:
        lines.append(f"  ... and {len(s['folders']) - 40} more folders")
    if p.get("already_in_place"):
        lines.append(f"already in place: {p['already_in_place']}")
    if p.get("undated"):
        lines.append(f"left alone, no reliable date: {len(p['undated'])} (use --include-undated to file them by file time)")
    if p.get("held"):
        lines.append(f"held back: {len(p['held'])}")
    for m in p["moves"][:limit]:
        lines.append(f"  {m['src']}\n    -> {m['dst']}  [{m['reason']}]")
    return "\n".join(lines)


def cmd_show(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    p = planner.load(root)
    if not p:
        sys.exit("No plan. Run `plan` or `clean --plan ...` first.")
    out(args, p, _plan_text(p, args.limit))


def cmd_apply(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    p = planner.load(root)
    if not p:
        sys.exit("No plan to apply.")
    if not args.yes:
        sys.exit("Add --yes to carry out the plan (review it first with `show`).")
    r = applier.run(p, progress=progress)
    text = [f"{'copied' if r['op'] == 'copy' else 'moved'} {r['done']} files; undo with `undo {root} --yes`"]
    text += [f"  ! {x}" for x in r["problems"][:20]]
    if r["empty_folders"]:
        text.append(f"{len(r['empty_folders'])} folders are empty now (left in place)")
    out(args, r, "\n".join(text))


def cmd_undo(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    if not args.yes:
        sys.exit("Add --yes to put the files from the last apply back.")
    r = applier.undo(root)
    out(args, r, "\n".join([f"put back {r['done']} files"] + [f"  ! {x}" for x in r["problems"][:20]]))


def cmd_review(args, cfg):
    root = Path(args.folder).expanduser().resolve()
    a = args.action
    if a == "build":
        c = need_catalog(root)
        report = cleaner.load_report(root) or cleaner.analyse(c, cfg, progress=progress)
        d, run = rv.build(c, report, cfg, progress=progress)
        k = run["counts"]
        return out(args, {"run": run["id"], "page": str(d / "index.html"), "counts": k},
                   f"run {run['id']}: Keep {k['keep']}, Maybe {k['maybe']}, Set aside {k['set_aside']}"
                   + (f"; {run['videos_skipped']} videos not reviewed" if run["videos_skipped"] else "")
                   + f"\npage: {d / 'index.html'}")
    if a == "list":
        runs = rv.list_runs(root)
        return out(args, runs, "\n".join(f"  {r['id']}  Keep {r['counts']['keep']}, Maybe {r['counts']['maybe']}, "
                                         f"Set aside {r['counts']['set_aside']}"
                                         + ("  (applied)" if r["applied"] else "") + f"\n    {r['path']}" for r in runs)
                   or "no runs yet")
    if a == "sheets":
        files = rv.sheets(root, args.run, args.only)
        return out(args, files, f"{len(files)} contact sheets\n" + "\n".join(f"  {f}" for f in files))
    if a == "mark":
        if not (args.as_ and args.nums):
            sys.exit("mark needs --as keep|maybe|set_aside and --nums 3,17,40")
        r = rv.mark(root, args.run, [int(x) for x in args.nums.split(",") if x.strip()], args.as_, args.reason)
        return out(args, r, f"changed {r['changed']}; now Keep {r['counts']['keep']}, Maybe {r['counts']['maybe']}, "
                            f"Set aside {r['counts']['set_aside']}")
    if a == "import":
        if not args.file:
            sys.exit("import needs the exported JSON file")
        r = rv.import_decisions(root, args.run, Path(args.file).expanduser())
        return out(args, r, f"imported: {r['changed']} decisions changed; now Keep {r['counts']['keep']}, "
                            f"Maybe {r['counts']['maybe']}, Set aside {r['counts']['set_aside']}")
    if a == "apply":
        if not args.yes:
            sys.exit("Add --yes to write the decisions (Immich ratings/tags, or .xmp / a move plan in a folder).")
        mode = "xmp" if args.xmp else ("move" if args.move else None)
        r = rv.apply(root, args.run, cfg, args.ratings, args.tags, mode)
        return out(args, r, json.dumps({k: v for k, v in r.items()}, indent=1))


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    ap = argparse.ArgumentParser(prog="photos", description=__doc__, parents=[common],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    _add = sub.add_parser

    def add_parser(name):
        return _add(name, parents=[common])
    sub.add_parser = add_parser

    sub.add_parser("config")
    p = sub.add_parser("scan")
    p.add_argument("folder")
    p.add_argument("--backend", choices=["folder", "immich"], required=True)
    p.add_argument("--not-immich", action="store_true", help="ignore an Immich marker file (only if you're sure)")

    p = sub.add_parser("events")
    p.add_argument("folder")
    p.add_argument("action", nargs="?", choices=["list", "confirm", "ignore", "add", "remove"], default="list")
    p.add_argument("id", nargs="?")
    p.add_argument("--name")
    p.add_argument("--from", dest="date_from")
    p.add_argument("--to", dest="date_to")
    p.add_argument("--all", action="store_true", help="include ignored events")

    p = sub.add_parser("clean")
    p.add_argument("folder")
    p.add_argument("--plan", help="comma list: exact, near, bursts, blurry")

    p = sub.add_parser("plan")
    p.add_argument("folder")
    p.add_argument("--target")
    p.add_argument("--copy", action="store_true")
    p.add_argument("--include-undated", action="store_true")

    p = sub.add_parser("show")
    p.add_argument("folder")
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("review")
    p.add_argument("folder")
    p.add_argument("action", choices=["build", "list", "sheets", "mark", "import", "apply"])
    p.add_argument("file", nargs="?")
    p.add_argument("--run")
    p.add_argument("--only", choices=["keep", "maybe", "set_aside"])
    p.add_argument("--as", dest="as_", choices=["keep", "maybe", "set_aside"])
    p.add_argument("--nums")
    p.add_argument("--reason")
    p.add_argument("--ratings", action="store_true")
    p.add_argument("--tags", action="store_true")
    p.add_argument("--xmp", action="store_true")
    p.add_argument("--move", action="store_true")
    p.add_argument("--yes", action="store_true")

    for name in ("apply", "undo"):
        p = sub.add_parser(name)
        p.add_argument("folder")
        p.add_argument("--yes", action="store_true")

    args = ap.parse_args(argv)
    # --json and --config work before or after the command.
    args.json = getattr(args, "json", False)
    args.config = getattr(args, "config", None)
    cfg = conf.load(args.config)
    if args.cmd == "events" and args.action in ("confirm", "ignore", "remove") and not args.id:
        ap.error(f"events {args.action} needs an event id")
    if args.cmd == "events" and args.action == "add" and not (args.name and args.date_from and args.date_to):
        ap.error("events add needs --name, --from and --to")
    try:
        globals()[f"cmd_{args.cmd}"](args, cfg)
    except (KeyError, ValueError, immich.NotReady, ImmichError) as e:
        sys.exit(str(e).strip("'\""))


if __name__ == "__main__":
    main()
