"""Find duplicates, bursts, similar shots, blurry and badly exposed photos.

  exact duplicates  same bytes (Immich checksum, else size then SHA-1)
  similar shots     same day and dHash within clean.near_duplicate_distance
                    bits, or the same Immich duplicate group
  bursts            same camera, shots at most clean.burst_gap_seconds apart,
                    or a name(0).jpg, name(1).jpg series
  blurry            tile-based sharpness below clean.blur_threshold: the
                    sharpest regions count, so bokeh shots pass
  exposure          mostly black or mostly blown-out frames

Files in one bundle (RAW + JPEG, Live Photo pairs) are never duplicates of
each other. Videos are not analysed. Every measurement is kept in clean.json
so `review` can build its page without opening the photos again.
"""
from __future__ import annotations

import io
import json
import re
from collections import defaultdict
from pathlib import Path

from . import metadata as md
from . import sharp as sh
from .catalog import state_dir
from .plan import build_moves, file_hash


def _dhash(img) -> int:
    from PIL import Image
    small = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    px = list(small.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def _open(root: Path, item: dict, client):
    img = md.open_image(root / item["rel"], draft=1024)
    if img is None and client and item.get("immich_id"):
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(client.thumbnail(item["immich_id"], "preview")))
            img.load()
        except Exception:
            img = None
    return img


def measure_one(root: Path, item: dict, client=None) -> dict | None:
    img = _open(root, item, client)
    if img is None:
        return None
    try:
        m = sh.measure(sh.to_gray(img))
        m["hash"] = _dhash(img)
        return m
    finally:
        img.close()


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


def keep_rank(i: dict, score: float | None = None):
    """Best copy first: sharpest, most pixels, biggest file, not a WhatsApp/edited copy, shortest name."""
    name = i["rel"].lower()
    lesser = any(k in name for k in ("whatsapp", "-wa0", "_wa0", "copy", " - copy", "edited"))
    return (-(score or 0), -(i.get("width") or 0) * (i.get("height") or 0), -i["size"], lesser, len(i["rel"]), i["rel"])


_SERIES = re.compile(r"^(.*)\((\d+)\)$")
_SCREENSHOT = re.compile(r"screenshot|screen_shot|scrnshot", re.I)


def analyse(catalog: dict, cfg: dict, progress=None) -> dict:
    root = Path(catalog["root"])
    c = cfg["clean"]
    items = catalog["items"]
    photos = [i for i in items if i["kind"] == "photo"]
    by_rel = {i["rel"]: i for i in items}
    client = None
    if catalog.get("backend") == "immich":
        from .immich_api import Client
        client = Client(cfg)

    # Exact duplicates.
    exact = []
    if any(i.get("immich_checksum") for i in items):
        by_sum = defaultdict(list)
        for i in items:
            if i.get("immich_checksum"):
                by_sum[i["immich_checksum"]].append(i)
        candidates = list(by_sum.values())
    else:
        by_size = defaultdict(list)
        for i in items:
            by_size[i["size"]].append(i)
        candidates = []
        for group in by_size.values():
            if len(group) > 1:
                by_hash = defaultdict(list)
                for i in group:
                    by_hash[file_hash(root / i["rel"])].append(i)
                candidates.extend(by_hash.values())
    for g in candidates:
        if len(g) > 1 and len({x["bundle"] for x in g}) > 1:
            g = sorted(g, key=keep_rank)
            exact.append({"keep": g[0]["rel"], "others": [x["rel"] for x in g[1:]]})
    exact_files = {r for g in exact for r in g["others"]}

    # Measurements.
    scores: dict[str, dict] = {}
    unreadable = []
    for n, i in enumerate(photos, 1):
        if i["rel"] in exact_files:
            continue
        m = measure_one(root, i, client)
        if m is None:
            unreadable.append(i["rel"])
        else:
            scores[i["rel"]] = m
        if progress and n % 100 == 0:
            progress(n, len(photos))

    # Bursts: time chains per camera, plus name(n) series.
    burst_uf = _UF()
    seq = sorted((i for i in photos if i["rel"] in scores),
                 key=lambda i: (i.get("make") or "", i.get("model") or "", i["ts"]))
    for a, b in zip(seq, seq[1:]):
        if (a.get("make"), a.get("model")) == (b.get("make"), b.get("model")) and \
                0 <= b["ts"] - a["ts"] <= float(c["burst_gap_seconds"]):
            burst_uf.union(a["rel"], b["rel"])
    series = defaultdict(list)
    for i in photos:
        m = _SERIES.match(Path(i["name"]).stem)
        if m and i["rel"] in scores:
            series[(str(Path(i["rel"]).parent), m.group(1))].append(i["rel"])
    for rels in series.values():
        for r in rels[1:]:
            burst_uf.union(rels[0], r)
    groups = defaultdict(list)
    for r in scores:
        groups[burst_uf.find(r)].append(r)
    bursts = []
    for g in groups.values():
        if len(g) >= int(c["burst_min"]) or (len(g) >= 2 and any(_SERIES.match(Path(by_rel[r]["name"]).stem) for r in g)):
            g.sort(key=lambda r: by_rel[r]["ts"])
            pick = sorted(g, key=lambda r: keep_rank(by_rel[r], scores[r]["sharp"]))[0]
            bursts.append({"pick": pick, "shots": g, "first": by_rel[g[0]]["local"]})
    in_burst = {r: n for n, b in enumerate(bursts) for r in b["shots"]}

    # Similar shots: same day by dHash, or the same Immich duplicate group.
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
    dup_groups = defaultdict(list)
    for r in scores:
        d = by_rel[r].get("immich_duplicate")
        if d:
            dup_groups[d].append(r)
    for rels in dup_groups.values():
        for r in rels[1:]:
            near_uf.union(rels[0], r)
    ng = defaultdict(list)
    for r in scores:
        ng[near_uf.find(r)].append(r)
    near = []
    for g in ng.values():
        if len(g) > 1:
            g = sorted(g, key=lambda r: keep_rank(by_rel[r], scores[r]["sharp"]))
            near.append({"keep": g[0], "others": g[1:]})

    # Blurry (absolute), exposure, screenshots.
    thr = float(c["blur_threshold"])
    blurry = sorted(({"rel": r, "score": s["sharp"]} for r, s in scores.items()
                     if s["sharp"] is not None and s["sharp"] < thr), key=lambda x: x["score"])
    exposure = [{"rel": r, "issue": "dark" if s["dark"] > 0.6 else "blown out"} for r, s in scores.items()
                if s["dark"] > 0.6 or s["bright"] > 0.5]
    screenshots = [i["rel"] for i in photos if _SCREENSHOT.search(i["name"]) or
                   (not i.get("make") and i["name"].lower().endswith(".png"))]

    report = {
        "exact_duplicates": exact,
        "near_duplicates": near,
        "bursts": bursts,
        "blurry": blurry,
        "exposure": exposure,
        "screenshots": screenshots,
        "unreadable": unreadable,
        "scores": {r: {k: v for k, v in s.items() if k != "hash"} for r, s in scores.items()},
        "counts": {
            "photos": len(photos), "analysed": len(scores),
            "exact_groups": len(exact), "exact_extra_files": len(exact_files),
            "near_groups": len(near), "near_extra_files": sum(len(g["others"]) for g in near),
            "bursts": len(bursts), "burst_shots": sum(len(b["shots"]) for b in bursts),
            "blurry": len(blurry), "exposure": len(exposure), "screenshots": len(screenshots),
            "unreadable": len(unreadable),
        },
    }
    (state_dir(root) / "clean.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def load_report(root: Path) -> dict | None:
    p = state_dir(root) / "clean.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def build_plan(catalog: dict, report: dict, include: set[str]) -> dict:
    """Folder backend only. include: any of {'exact', 'near', 'bursts', 'blurry'}."""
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
                    send(r, "_review/bursts", f"burst {n}, pick is {b['pick']}")
    if "blurry" in include:
        for x in report["blurry"]:
            send(x["rel"], "_review/blurry", f"sharpness {x['score']}")
    seen, unique = set(), []
    for m in moves:
        if m["src"] not in seen:
            seen.add(m["src"])
            unique.append(m)
    return build_moves(root, "clean", unique, {"held": held, "include": sorted(include)})
