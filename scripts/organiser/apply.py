"""Carry out a plan, and undo the last one.

Every move is written to a journal before the next one starts, so `undo` can
put files back even after an interruption. Nothing is ever deleted: duplicates
and rejects go to _to_delete/ or _review/ for you to look at. Folders that a
move leaves empty are reported, not removed; `undo` removes only the folders
that apply itself created, and only when they are empty again.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from .catalog import state_dir


def _journal_dir(root: Path) -> Path:
    d = state_dir(root) / "journal"
    d.mkdir(exist_ok=True)
    return d


def run(plan: dict, progress=None) -> dict:
    root = Path(plan["root"])
    op = plan.get("op", "move")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    journal = _journal_dir(root) / f"{stamp}-{plan['type']}.jsonl"
    done, problems = 0, []
    src_dirs: set[Path] = set()
    with journal.open("a", encoding="utf-8") as log:
        for n, m in enumerate(plan["moves"], 1):
            src, dst = Path(m["src"]), Path(m["dst"])
            if not src.exists():
                problems.append(f"missing now, skipped: {src}")
                continue
            if dst.exists():
                problems.append(f"target appeared since planning, skipped: {dst}")
                continue
            new_dirs = []
            d = dst.parent
            while not d.exists():
                new_dirs.append(d)
                d = d.parent
            dst.parent.mkdir(parents=True, exist_ok=True)
            for nd in reversed(new_dirs):
                log.write(json.dumps({"op": "mkdir", "dst": str(nd)}) + "\n")
            if op == "copy":
                shutil.copy2(src, dst)
            else:
                shutil.move(str(src), str(dst))
                src_dirs.add(src.parent)
            log.write(json.dumps({"op": op, "src": str(src), "dst": str(dst)}) + "\n")
            log.flush()
            done += 1
            if progress and n % 200 == 0:
                progress(n, len(plan["moves"]))
    empty = sorted(str(d) for d in src_dirs if d.exists() and not any(d.iterdir()))
    _invalidate(root)
    return {"done": done, "problems": problems, "journal": str(journal), "empty_folders": empty, "op": op}


def _invalidate(root: Path) -> None:
    """Catalog and plan describe the old layout now."""
    for name in ("catalog.json", "plan.json"):
        p = state_dir(root) / name
        if p.exists():
            p.rename(p.with_suffix(".json.stale"))


def undo(root: Path) -> dict:
    journals = sorted(p for p in _journal_dir(root).glob("*.jsonl") if not p.name.endswith(".undone.jsonl"))
    if not journals:
        return {"done": 0, "problems": ["nothing to undo"]}
    last = journals[-1]
    entries = [json.loads(l) for l in last.read_text(encoding="utf-8").splitlines() if l.strip()]
    done, problems, copies = 0, [], 0
    made = []
    for e in reversed(entries):
        if e["op"] == "mkdir":
            made.append(Path(e["dst"]))
            continue
        src, dst = Path(e["src"]), Path(e["dst"])
        if e["op"] == "copy":
            copies += 1
            continue
        if not dst.exists():
            problems.append(f"no longer at {dst}")
            continue
        if src.exists():
            problems.append(f"something else is at the original place now, left as is: {src}")
            continue
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(src))
        done += 1
    # Folders this apply created, removed only if they are empty again (deepest first).
    for d in sorted(made, key=lambda p: len(p.parts), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass
    os.replace(last, last.with_name(last.stem + ".undone.jsonl"))
    _invalidate(root)
    if copies:
        problems.append(f"{copies} copies were left where they were copied to; delete them yourself if you don't want them")
    return {"done": done, "problems": problems, "journal": str(last)}
