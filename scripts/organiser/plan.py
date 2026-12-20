"""Turn decisions into a list of file moves. Nothing moves here.

A plan is written to plan.json in the state folder and printed as a summary.
`apply` carries it out later, only on request.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path, PurePosixPath

from .catalog import state_dir


def file_hash(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha1()
    with path.open("rb") as fh:
        while b := fh.read(chunk):
            h.update(b)
    return h.hexdigest()


def same_content(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_size == b.stat().st_size and file_hash(a) == file_hash(b)
    except OSError:
        return False


def _bundles(catalog: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in catalog["items"]:
        b = out.setdefault(i["bundle"], {"items": [], "files": []})
        b["items"].append(i)
        b["files"].append(i["rel"])
    for key, extra in catalog.get("companions", {}).items():
        if key in out:
            out[key]["files"].extend(extra)
    for b in out.values():
        # Primary: best-dated media file, photos before videos.
        rank = {"exif": 0, "exif-utc": 1, "filename": 2, "mtime": 3}
        b["primary"] = sorted(b["items"], key=lambda i: (rank.get(i["date_source"], 9), i["kind"] != "photo"))[0]
        b["files"] = sorted(set(b["files"]))
    return out


def _with_suffix(name: str, n: int) -> str:
    p = PurePosixPath(name)
    stem, exts = p.name, ""
    while PurePosixPath(stem).suffix:
        exts = PurePosixPath(stem).suffix + exts
        stem = PurePosixPath(stem).stem
    return f"{stem}_{n}{exts}"


def build_sort(catalog: dict, events: list[dict], cfg: dict, target: Path | None,
               include_undated: bool = False, copy: bool = False) -> dict:
    root = Path(catalog["root"])
    target = (target or root).resolve()
    confirmed = [e for e in events if e["status"] == "confirmed"]
    layout = cfg["layout"]
    moves, skipped, undated, already = [], [], [], 0
    claimed: dict[str, str] = {}   # dst -> src

    for key, b in sorted(_bundles(catalog).items()):
        p = b["primary"]
        if p["date_source"] == "mtime" and not include_undated:
            undated.extend(b["files"])
            continue
        ev = next((e for e in confirmed if e["start_ts"] <= p["ts"] <= e["end_ts"]), None)
        d = date.fromisoformat(p["local"][:10])
        folder = ev["name"] if ev else layout["month_folder"].format(yyyy=f"{d:%Y}", mm=f"{d:%m}")
        if ev:
            # Year of the event folder is the event's start year, so a New Year trip stays together.
            d = date.fromisoformat(ev["start"])

        def dst_for(rel: str, suffix: int = 0) -> str:
            name = PurePosixPath(rel).name
            if suffix:
                name = _with_suffix(name, suffix)
            return layout["pattern"].format(yyyy=f"{d:%Y}", mm=f"{d:%m}", folder=folder,
                                            source=p["source"], filename=name)

        suffix = 0
        while True:
            pairs = [(rel, dst_for(rel, suffix)) for rel in b["files"]]
            clash = False
            for rel, dst in pairs:
                src_abs, dst_abs = root / rel, target / dst
                if src_abs.resolve() == dst_abs.resolve():
                    continue
                if dst in claimed or dst_abs.exists():
                    if dst_abs.exists() and same_content(src_abs, dst_abs):
                        continue        # handled below as a duplicate
                    clash = True
                    break
            if not clash:
                break
            suffix += 1

        for rel, dst in pairs:
            src_abs, dst_abs = root / rel, target / dst
            if src_abs.resolve() == dst_abs.resolve():
                already += 1
                continue
            if dst_abs.exists() and same_content(src_abs, dst_abs):
                dup_dst = f"_to_delete/duplicates/{rel}"
                moves.append({"src": str(src_abs), "dst": str(root / dup_dst), "bundle": key,
                              "reason": f"identical copy already at {dst}"})
                continue
            claimed[dst] = rel
            moves.append({"src": str(src_abs), "dst": str(dst_abs), "bundle": key,
                          "reason": f"event {ev['name']}" if ev else "month",
                          **({"renamed": True} if suffix else {})})

    return _write(root, {
        "type": "sort", "root": str(root), "target": str(target), "op": "copy" if copy else "move",
        "created": time.time(), "moves": moves, "undated": undated, "already_in_place": already,
        "skipped": skipped,
    })


def _write(root: Path, plan: dict) -> dict:
    folders = Counter(str(Path(m["dst"]).parent) for m in plan["moves"])
    plan["summary"] = {"files": len(plan["moves"]), "folders": dict(sorted(folders.items())),
                       "renamed": sum(1 for m in plan["moves"] if m.get("renamed"))}
    (state_dir(root) / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    return plan


def load(root: Path) -> dict | None:
    p = state_dir(root) / "plan.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def build_moves(root: Path, kind: str, moves: list[dict], extra: dict | None = None) -> dict:
    """Plans from the cleanup pass reuse the same file and apply step."""
    return _write(root, {"type": kind, "root": str(root.resolve()), "target": str(root.resolve()),
                         "op": "move", "created": time.time(), "moves": moves, **(extra or {})})
