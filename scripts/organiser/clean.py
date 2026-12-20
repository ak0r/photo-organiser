"""Find duplicates, bursts and blurry photos. Report first, plan on request.

  exact duplicates  same bytes (size, then SHA-1)
  near duplicates   same day, dHash within clean.near_duplicate_distance bits;
                    resized or re-saved copies, WhatsApp versions
  bursts            same camera, shots no more than clean.burst_gap_seconds
                    apart, or Samsung-style name(0).jpg, name(1).jpg series
  blurry            variance of the Laplacian below clean.blur_threshold

Files in one bundle (RAW + JPEG, Live Photo pairs) are never duplicates of
each other. The sharpest shot of a burst is suggested as its pick.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from . import metadata as md
from .catalog import state_dir
from .plan import build_moves, file_hash


def _gray(path: Path, size: int):
    import numpy as np
    img = md.open_image(path)
    if img is None:
        return None
    try:
        img = img.convert("L")
        img.thumbnail((size, size))
        return np.asarray(img, dtype=np.float32)
    finally:
        img.close()


def dhash(path: Path) -> int | None:
    from PIL import Image
    img = md.open_image(path)
    if img is None:
        return None
    try:
        small = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        px = list(small.getdata())
    finally:
        img.close()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def sharpness(path: Path) -> float | None:
    a = _gray(path, 512)
    if a is None or a.shape[0] < 3 or a.shape[1] < 3:
        return None
    lap = 4 * a[1:-1, 1:-1] - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]
    return float(lap.var())


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def _keep_rank(i: dict):
    """Best copy first: most pixels, biggest file, not a WhatsApp/edited copy, shortest name."""
    name = i["rel"].lower()
    lesser = any(k in name for k in ("whatsapp", "-wa0", "_wa0", "copy", "(1)", " - copy", "edited"))
    return (-(i.get("width") or 0) * (i.get("height") or 0), -i["size"], lesser, len(i["rel"]), i["rel"])


_SERIES = re.compile(r"^(.*)\((\d+)\)$")


def analyse(catalog: dict, cfg: dict, progress=None) -> dict:
    root = Path(catalog["root"])
    c = cfg["clean"]
    items = catalog["items"]
    photos = [i for i in items if i["kind"] == "photo"]

    # Exact duplicates.
    by_size = defaultdict(list)
    for i in items:
        by_size[i["size"]].append(i)
    exact = []
    for group in by_size.values():
        if len(group) < 2:
            continue
        by_hash = defaultdict(list)
        for i in group:
            by_hash[file_hash(root / i["rel"])].append(i)
        for g in by_hash.values():
            if len({x["bundle"] for x in g}) > 1:
                g = sorted(g, key=_keep_rank)
                exact.append({"keep": g[0]["rel"], "others": [x["rel"] for x in g[1:]]})
    exact_files = {r for g in exact for r in g["others"]}

    # Scores for openable photos.
    scores: dict[str, dict] = {}
    unreadable = 0
    for n, i in enumerate(photos, 1):
        if i["rel"] in exact_files:
            continue
        p = root / i["rel"]
        h, s = dhash(p), sharpness(p)
        if h is None:
            unreadable += 1
            continue
        scores[i["rel"]] = {"hash": h, "sharp": s}
        if progress and n % 100 == 0:
            progress(n, len(photos))

    # Bursts.
    burst_uf = _UF()
    seq = sorted((i for i in photos if i["rel"] in scores), key=lambda i: (i.get("make") or "", i.get("model") or "", i["ts"]))
    for a, b in zip(seq, seq[1:]):
        if (a.get("make"), a.get("model")) == (b.get("make"), b.get("model")) and \
                0 <= b["ts"] - a["ts"] <= float(c["burst_gap_seconds"]):
            burst_uf.union(a["rel"], b["rel"])
    series = defaultdict(list)
    for i in photos:
        stem = Path(i["name"]).stem
        m = _SERIES.match(stem)
        if m and i["rel"] in scores:
            series[(str(Path(i["rel"]).parent), m.group(1))].append(i["rel"])
    for rels in series.values():
        for r in rels[1:]:
            burst_uf.union(rels[0], r)
    groups = defaultdict(list)
    for r in scores:
        groups[burst_uf.find(r)].append(r)
    by_rel = {i["rel"]: i for i in items}
    bursts = []
    for g in groups.values():
        if len(g) >= int(c["burst_min"]):
            g.sort(key=lambda r: by_rel[r]["ts"])
            pick = max(g, key=lambda r: scores[r]["sharp"] or 0)
            bursts.append({"pick": pick, "shots": g, "first": by_rel[g[0]]["local"]})
    in_burst = {r: n for n, b in enumerate(bursts) for r in b["shots"]}

    # Near duplicates: same day, not the same bundle, not the same burst.
    dist = int(c["near_duplicate_distance"])
    near_uf = _UF()
    by_day = defaultdict(list)
    for r in scores:
        by_day[by_rel[r]["local"][:10]].append(r)
    for rels in by_day.values():
        for x in range(len(rels)):
            for y in range(x + 1, len(rels)):
                a, b = rels[x], rels[y]
                if by_rel[a]["bundle"] == by_rel[b]["bundle"]:
                    continue
                if a in in_burst and in_burst.get(a) == in_burst.get(b):
                    continue
                if bin(scores[a]["hash"] ^ scores[b]["hash"]).count("1") <= dist:
                    near_uf.union(a, b)
    ng = defaultdict(list)
    for r in scores:
        ng[near_uf.find(r)].append(r)
    near = []
    for g in ng.values():
        if len(g) > 1:
            g = sorted(g, key=lambda r: _keep_rank(by_rel[r]))
            near.append({"keep": g[0], "others": g[1:]})

    # Blurry.
    thr = float(c["blur_threshold"])
    blurry = sorted(({"rel": r, "score": round(s["sharp"], 1)} for r, s in scores.items()
                     if s["sharp"] is not None and s["sharp"] < thr and r not in in_burst),
                    key=lambda x: x["score"])

    report = {
        "exact_duplicates": exact,
        "near_duplicates": near,
        "bursts": bursts,
        "blurry": blurry,
        "unreadable_photos": unreadable,
        "counts": {
            "exact_groups": len(exact), "exact_extra_files": len(exact_files),
            "near_groups": len(near), "near_extra_files": sum(len(g["others"]) for g in near),
            "bursts": len(bursts), "burst_shots": sum(len(b["shots"]) for b in bursts),
            "blurry": len(blurry), "unreadable": unreadable,
        },
    }
    (state_dir(root) / "clean.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def load_report(root: Path) -> dict | None:
    p = state_dir(root) / "clean.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def build_plan(catalog: dict, report: dict, include: set[str]) -> dict:
    """include: any of {'exact', 'near', 'bursts', 'blurry'}."""
    root = Path(catalog["root"])
    bundles = defaultdict(list)
    for i in catalog["items"]:
        bundles[i["bundle"]].append(i["rel"])
    comp = catalog.get("companions", {})
    by_rel = {i["rel"]: i for i in catalog["items"]}
    moves, held = [], []

    def send(rel: str, where: str, reason: str):
        b = by_rel[rel]["bundle"]
        if len(bundles[b]) > 1:
            held.append(f"{rel}: part of a RAW/JPEG or Live Photo pair, left for you to decide")
            return
        for f in [rel, *comp.get(b, [])]:
            moves.append({"src": str(root / f), "dst": str(root / where / f), "bundle": b, "reason": reason})

    if "exact" in include:
        for g in report["exact_duplicates"]:
            for r in g["others"]:
                send(r, "_to_delete/duplicates", f"identical to {g['keep']}")
    if "near" in include:
        for g in report["near_duplicates"]:
            for r in g["others"]:
                send(r, "_review/near-duplicates", f"looks like {g['keep']}")
    if "bursts" in include:
        for n, b in enumerate(report["bursts"], 1):
            for r in b["shots"]:
                if r != b["pick"]:
                    send(r, f"_review/bursts", f"burst {n}, pick is {b['pick']}")
    if "blurry" in include:
        for x in report["blurry"]:
            send(x["rel"], "_review/blurry", f"sharpness {x['score']}")
    seen, unique = set(), []
    for m in moves:
        if m["src"] not in seen:
            seen.add(m["src"])
            unique.append(m)
    return build_moves(root, "clean", unique, {"held": held, "include": sorted(include)})
