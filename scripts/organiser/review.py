"""Review runs: Keep / Maybe / Set aside per photo, with a page to check them.

`review build` turns the cleanup measurements into a decision and a one-line
reason for every photo, and writes a run folder in the state folder:

    runs/<YYYYMMDD-HHMMSS>/
        index.html      the review page (open it in a browser)
        thumbs/         small JPEG thumbnails
        run.json        decisions, reasons, groups
        sheets/         contact sheets, only if `review sheets` is run

Nothing is written into the photo folder or Immich by `build`. Decisions only
leave the run through `review apply`, after you approve:
    Immich backend: ratings and/or tags on the matching assets
    Folder backend: .xmp sidecars with a rating, or Set aside moved to _review/
"""
from __future__ import annotations

import html
import io
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

from . import metadata as md
from .catalog import state_dir
from .clean import _UF, keep_rank

LABEL = {"keep": "Keep", "maybe": "Maybe", "set_aside": "Set aside"}


def runs_dir(root: Path) -> Path:
    d = state_dir(root) / "runs"
    d.mkdir(exist_ok=True)
    return d


def list_runs(root: Path) -> list[dict]:
    out = []
    for d in sorted(runs_dir(root).iterdir()):
        f = d / "run.json"
        if f.exists():
            r = json.loads(f.read_text(encoding="utf-8"))
            out.append({"id": d.name, "path": str(d / "index.html"), "counts": r["counts"],
                        "applied": r.get("applied", [])})
    return out


def load_run(root: Path, run_id: str | None) -> tuple[Path, dict]:
    runs = list_runs(root)
    if not runs:
        raise ValueError("No review runs yet. Run `review build` first.")
    rid = run_id or runs[-1]["id"]
    d = runs_dir(root) / rid
    if not (d / "run.json").exists():
        raise ValueError(f"No run {rid}. Runs: {', '.join(r['id'] for r in runs)}")
    return d, json.loads((d / "run.json").read_text(encoding="utf-8"))


def _save(d: Path, run: dict) -> None:
    c = defaultdict(int)
    for p in run["photos"]:
        c[p["d"]] += 1
    run["counts"] = {k: c.get(k, 0) for k in LABEL}
    (d / "run.json").write_text(json.dumps(run, indent=1), encoding="utf-8")
    (d / "index.html").write_text(_page(run), encoding="utf-8")


# ---------------------------------------------------------------- decide

def decide(catalog: dict, report: dict, cfg: dict) -> list[dict]:
    c = cfg["clean"]
    # One entry per bundle: the JPEG/HEIC stands for its RAW and Live Photo partners,
    # which get the same decision when it is applied.
    bundle_members: dict[str, list[dict]] = defaultdict(list)
    for i in catalog["items"]:
        bundle_members[i["bundle"]].append(i)
    items = {}
    for b, its in bundle_members.items():
        photos_ = [i for i in its if i["kind"] == "photo"]
        if not photos_:
            continue
        lead = sorted(photos_, key=lambda i: (i["rel"].lower().endswith(tuple(md.RAW_EXT)), i["rel"]))[0]
        items[lead["rel"]] = lead
    scores = report["scores"]
    sharp = {r: (s.get("sharp") or 0) for r, s in scores.items()}

    uf = _UF()
    kind: dict[str, set] = defaultdict(set)
    for g in report["exact_duplicates"]:
        for r in g["others"]:
            uf.union(g["keep"], r)
            kind[r].add("exact")
    for g in report["near_duplicates"]:
        for r in g["others"]:
            uf.union(g["keep"], r)
    for b in report["bursts"]:
        for r in b["shots"][1:]:
            uf.union(b["shots"][0], r)
        for r in b["shots"]:
            kind[r].add("burst")
    groups = defaultdict(list)
    for r in items:
        groups[uf.find(r)].append(r)

    ordered = sorted(items.values(), key=lambda i: (i["ts"], i["name"]))
    num = {i["rel"]: n for n, i in enumerate(ordered, 1)}
    blurry = {x["rel"] for x in report["blurry"]}
    exposure = {x["rel"]: x["issue"] for x in report["exposure"]}
    screens = set(report["screenshots"])
    unreadable = set(report["unreadable"])

    # Day medians from photos that are a group's best (or alone).
    day_vals = defaultdict(list)
    picks: dict[str, str] = {}
    for members in groups.values():
        pick = sorted(members, key=lambda r: keep_rank(items[r], sharp.get(r)))[0]
        for r in members:
            picks[r] = pick
        if pick in sharp:
            day_vals[items[pick]["local"][:10]].append(sharp[pick])
    day_med = {d: statistics.median(v) for d, v in day_vals.items() if v}

    gid = {}
    for n, (key, members) in enumerate(sorted(groups.items(), key=lambda kv: min(items[r]["ts"] for r in kv[1])), 1):
        for r in members:
            gid[r] = n if len(members) > 1 else None

    out = []
    for i in ordered:
        r = i["rel"]
        pick = picks[r]
        size = len(groups[uf.find(r)])
        s = sharp.get(r)
        med = day_med.get(i["local"][:10])
        soft = s is not None and med and s < float(c["soft_ratio"]) * med
        if r in unreadable:
            d, why = "maybe", "not analysed (format can't be opened here); check it yourself"
        elif r in screens:
            d, why = "set_aside", "screenshot"
        elif size > 1 and r != pick:
            if "exact" in kind[r]:
                d, why = "set_aside", f"exact copy of #{num[pick]}"
            elif s is not None and sharp.get(pick) and s >= float(c["maybe_ratio"]) * sharp[pick] and r not in blurry:
                d, why = "maybe", f"close to #{num[pick]}, the best of {size} similar shots"
            else:
                d, why = "set_aside", f"#{num[pick]} is the best of {size} " + \
                         ("burst shots" if "burst" in kind[r] else "similar shots")
        elif r in blurry:
            d, why = "set_aside", "blurry" + (f", best of {size} similar shots though" if size > 1 else "")
        elif r in exposure:
            d, why = "maybe", f"{exposure[r]}"
        elif soft:
            d, why = "maybe", "softer than the rest of the day" + (f"; best of {size} similar shots" if size > 1 else "")
        else:
            d, why = "keep", f"best of {size} similar shots" if size > 1 else "sharp, nothing similar"
        out.append({"n": num[r], "rel": r, "name": i["name"], "day": i["local"][:10], "time": i["local"][11:16],
                    "d": d, "auto": d, "why": why, "group": gid[r], "sharp": s,
                    "immich_id": i.get("immich_id"), "link": i.get("immich_url"),
                    "members": [m["rel"] for m in bundle_members[i["bundle"]] if m["rel"] != r],
                    "member_ids": [m["immich_id"] for m in bundle_members[i["bundle"]] if m.get("immich_id")]})
    return out


# ---------------------------------------------------------------- build

def build(catalog: dict, report: dict, cfg: dict, progress=None) -> tuple[Path, dict]:
    root = Path(catalog["root"])
    rid = time.strftime("%Y%m%d-%H%M%S")
    d = runs_dir(root) / rid
    (d / "thumbs").mkdir(parents=True)
    photos = decide(catalog, report, cfg)
    size = int(cfg["review"]["thumb_size"])
    client = None
    if catalog.get("backend") == "immich":
        from .immich_api import Client
        client = Client(cfg)
    missing = 0
    for k, p in enumerate(photos, 1):
        out = d / "thumbs" / f"{p['n']}.jpg"
        img = md.open_image(root / p["rel"], draft=size)
        if img is None and client and p.get("immich_id"):
            try:
                from PIL import Image
                img = Image.open(io.BytesIO(client.thumbnail(p["immich_id"])))
                img.load()
            except Exception:
                img = None
        if img is None:
            missing += 1
            p["thumb"] = None
        else:
            try:
                img = img.convert("RGB")
                img.thumbnail((size, size))
                img.save(out, quality=72)
                p["thumb"] = f"thumbs/{p['n']}.jpg"
            finally:
                img.close()
        if not p.get("link"):
            p["link"] = (root / p["rel"]).resolve().as_uri()
        if progress and k % 200 == 0:
            progress(k, len(photos))
    videos = sum(1 for i in catalog["items"] if i["kind"] == "video")
    run = {"id": rid, "root": str(root), "backend": catalog.get("backend", "folder"), "created": time.time(),
           "photos": photos, "videos_skipped": videos, "thumbs_missing": missing, "applied": []}
    _save(d, run)
    return d, run


# ---------------------------------------------------------------- change

def mark(root: Path, run_id: str | None, nums: list[int], decision: str, reason: str | None) -> dict:
    if decision not in LABEL:
        raise ValueError(f"decision is one of {', '.join(LABEL)}")
    d, run = load_run(root, run_id)
    want = set(nums)
    hit = 0
    for p in run["photos"]:
        if p["n"] in want:
            p["d"] = decision
            if reason:
                p["why"] = reason
            hit += 1
    _save(d, run)
    return {"run": run["id"], "changed": hit, "counts": run["counts"]}


def import_decisions(root: Path, run_id: str | None, file: Path) -> dict:
    """Read the JSON the page exports."""
    d, run = load_run(root, run_id)
    data = json.loads(Path(file).read_text(encoding="utf-8"))
    if data.get("run") and data["run"] != run["id"]:
        raise ValueError(f"That export is from run {data['run']}, not {run['id']}. Pass --run {data['run']}.")
    dec = {int(k): v for k, v in data.get("decisions", {}).items()}
    changed = 0
    for p in run["photos"]:
        if p["n"] in dec and dec[p["n"]] in LABEL and dec[p["n"]] != p["d"]:
            p["d"] = dec[p["n"]]
            changed += 1
    _save(d, run)
    return {"run": run["id"], "changed": changed, "counts": run["counts"]}


def sheets(root: Path, run_id: str | None, decision: str | None, per_sheet: int = 30) -> list[str]:
    """Contact sheets of numbered thumbnails, for a visual pass."""
    from PIL import Image, ImageDraw
    d, run = load_run(root, run_id)
    sel = [p for p in run["photos"] if p.get("thumb") and (decision is None or p["d"] == decision)]
    out_dir = d / "sheets"
    out_dir.mkdir(exist_ok=True)
    cols, tw, th, pad = 6, 300, 225, 22
    files = []
    for s in range(0, len(sel), per_sheet):
        chunk = sel[s:s + per_sheet]
        rows = (len(chunk) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * (tw + 6), rows * (th + pad)), (30, 30, 30))
        draw = ImageDraw.Draw(sheet)
        for k, p in enumerate(chunk):
            im = Image.open(d / p["thumb"])
            im.thumbnail((tw, th))
            r, c = divmod(k, cols)
            x, y = c * (tw + 6), r * (th + pad)
            sheet.paste(im, (x + (tw - im.width) // 2, y + (th - im.height) // 2))
            draw.text((x + 4, y + th + 4), f"#{p['n']}  {LABEL[p['d']]}", fill=(255, 220, 0) if p["d"] != "keep" else (255, 255, 255))
        f = out_dir / f"sheet-{s // per_sheet + 1:03d}.jpg"
        sheet.save(f, quality=80)
        files.append(str(f))
    return files


# ---------------------------------------------------------------- apply

def apply(root: Path, run_id: str | None, cfg: dict, ratings: bool, tags: bool, folder_mode: str | None) -> dict:
    d, run = load_run(root, run_id)
    by = defaultdict(list)
    for p in run["photos"]:
        by[p["d"]].append(p)
    result = {"run": run["id"]}
    if run["backend"] == "immich":
        from .immich_api import Client
        client = Client(cfg)
        if not (ratings or tags):
            raise ValueError("Say what to write to Immich: --ratings, --tags, or both.")
        if ratings:
            rmap = cfg["review"]["ratings"]
            for k, ps in by.items():
                ids = [x for p in ps for x in (p.get("member_ids") or ([p["immich_id"]] if p.get("immich_id") else []))]
                if ids:
                    client.set_rating(ids, int(rmap[k]))
            result["ratings"] = {k: len(v) for k, v in by.items()}
        if tags:
            pre = cfg["review"]["tag_prefix"]
            result["tags"] = {}
            for k, ps in by.items():
                ids = [x for p in ps for x in (p.get("member_ids") or ([p["immich_id"]] if p.get("immich_id") else []))]
                if ids:
                    client.tag(f"{pre}/{k.replace('_', '-')}", ids)
                    result["tags"][f"{pre}/{k.replace('_', '-')}"] = len(ids)
        result["not_in_immich"] = sum(1 for p in run["photos"] if not p.get("immich_id"))
    else:
        if folder_mode == "xmp":
            rmap = cfg["review"]["ratings"]
            written, skipped = [], []
            for p in run["photos"]:
                side = root / (p["rel"] + ".xmp")
                if side.exists():
                    skipped.append(p["rel"])
                    continue
                side.write_text(_xmp(int(rmap[p["d"]])), encoding="utf-8")
                written.append(str(side))
            result["xmp_written"] = len(written)
            result["xmp_skipped_existing"] = len(skipped)
            (d / "xmp-written.txt").write_text("\n".join(written), encoding="utf-8")
            result["xmp_list"] = str(d / "xmp-written.txt")
        elif folder_mode == "move":
            from .plan import build_moves
            rels = []
            for p in by["set_aside"]:
                for rel in [p["rel"], *p.get("members", [])]:
                    rels.append(rel)
                    for side in (rel + ".xmp", str(Path(rel).with_suffix(".xmp"))):
                        if (root / side).exists() and side not in rels:
                            rels.append(side)       # sidecars travel with their photo
            reason = {r: p["why"] for p in by["set_aside"] for r in [p["rel"], *p.get("members", [])]}
            moves = [{"src": str(root / rel), "dst": str(root / "_review" / "set-aside" / rel), "bundle": rel,
                      "reason": reason.get(rel, "sidecar")} for rel in rels]
            plan = build_moves(root, "review", moves)
            result["plan"] = plan["summary"]
            result["next"] = "Review the plan with `show`, then `apply --yes`."
        else:
            raise ValueError("Folder backend: choose --xmp (rating sidecars) or --move (Set aside to _review/set-aside).")
    run.setdefault("applied", []).append({"at": time.time(), **{k: v for k, v in result.items() if k != 'run'}})
    _save(d, run)
    return result


def _xmp(rating: int) -> str:
    return ('<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            f'<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="{rating}"/>'
            '</rdf:RDF></x:xmpmeta>\n<?xpacket end="w"?>\n')


# ---------------------------------------------------------------- page

def _page(run: dict) -> str:
    data = json.dumps({"id": run["id"], "backend": run["backend"], "root": run["root"],
                       "videos": run.get("videos_skipped", 0),
                       "photos": [{k: p.get(k) for k in ("n", "name", "day", "time", "d", "auto", "why", "group",
                                                         "thumb", "link")} for p in run["photos"]]},
                      separators=(",", ":")).replace("</", "<\\/")
    title = html.escape(f"Review {run['id']} · {Path(run['root']).name}")
    return PAGE.replace("__TITLE__", title).replace("__DATA__", data)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#141414;--fg:#e8e8e8;--mut:#9a9a9a;--keep:#3fb950;--maybe:#d29922;--set:#f85149;--card:#1f1f1f}
*{box-sizing:border-box}body{margin:0;font:14px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;z-index:2;background:#101010ee;backdrop-filter:blur(6px);padding:10px 16px;
display:flex;flex-wrap:wrap;gap:10px;align-items:center;border-bottom:1px solid #2a2a2a}
h1{font-size:15px;margin:0 12px 0 0;font-weight:600}
.pill{border:1px solid #333;background:#1c1c1c;color:var(--fg);padding:5px 10px;border-radius:999px;cursor:pointer}
.pill.on{border-color:var(--fg)}.pill b{margin-left:4px}
select,button{background:#1c1c1c;color:var(--fg);border:1px solid #333;border-radius:6px;padding:5px 8px;font:inherit}
button{cursor:pointer}.sp{flex:1}.note{color:var(--mut);font-size:12px;padding:8px 16px}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px;padding:12px 16px}
.c{background:var(--card);border-radius:8px;overflow:hidden;border:2px solid transparent;position:relative}
.c.keep{border-color:var(--keep)}.c.maybe{border-color:var(--maybe)}.c.set_aside{border-color:var(--set);opacity:.75}
.c img{width:100%;aspect-ratio:4/3;object-fit:cover;display:block;background:#000;cursor:zoom-in}
.c .ph{aspect-ratio:4/3;display:grid;place-items:center;color:var(--mut);background:#000}
.m{padding:6px 8px}.t{color:var(--mut);font-size:12px}.nm{color:var(--mut);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.why{font-size:12px;margin-top:2px;min-height:2.6em}.ch{color:#58a6ff;font-size:11px}
.b{display:flex;gap:4px;margin-top:6px}.b button{flex:1;padding:3px 0;font-size:12px}
.b .k.on{background:var(--keep);color:#000}.b .y.on{background:var(--maybe);color:#000}.b .s.on{background:var(--set);color:#000}
.g{position:absolute;top:6px;left:6px;background:#000c;padding:1px 6px;border-radius:4px;font-size:11px;cursor:pointer}
#zoom{position:fixed;inset:0;background:#000e;display:none;place-items:center;z-index:5}#zoom img{max-width:94vw;max-height:88vh}
#zoom p{position:fixed;bottom:12px;left:0;right:0;text-align:center}#zoom a{color:#58a6ff}
</style></head><body>
<header>
<h1 id="ttl"></h1>
<span class="pill on" data-f="all">All<b id="c-all"></b></span>
<span class="pill" data-f="keep">Keep<b id="c-keep"></b></span>
<span class="pill" data-f="maybe">Maybe<b id="c-maybe"></b></span>
<span class="pill" data-f="set_aside">Set aside<b id="c-set_aside"></b></span>
<span class="pill" data-f="changed">Changed by you<b id="c-changed"></b></span>
<select id="day"><option value="">All days</option></select>
<label><input type="checkbox" id="grp"> only similar-shot groups</label>
<span class="sp"></span>
<button id="copy">Copy Keep names</button>
<button id="exp">Export decisions</button>
</header>
<div class="note" id="note"></div>
<main id="grid"></main>
<div id="zoom"><img alt=""><p></p></div>
<script>
const D=__DATA__;const KEY="po-review-"+D.id;let ov={};
try{ov=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(ov))}catch(e){}};
const dec=p=>ov[p.n]||p.d;let F="all",G=null;
const $=s=>document.querySelector(s);
$("#ttl").textContent=document.title;
$("#note").textContent=`${D.photos.length} photos${D.videos?`, ${D.videos} videos not reviewed`:""}. Decisions are suggestions: click a thumbnail to see it larger, press K / M / S (or the buttons) to change one. `+
 `Your changes stay in this browser. When you're done, Export decisions and tell Claude to apply them. Nothing changes in your photos or ${D.backend==="immich"?"Immich":"folders"} until then.`;
[...new Set(D.photos.map(p=>p.day))].sort().forEach(d=>{const o=document.createElement("option");o.value=o.textContent=d;$("#day").append(o)});
function counts(){const c={all:D.photos.length,keep:0,maybe:0,set_aside:0,changed:0};
 D.photos.forEach(p=>{c[dec(p)]++;if(ov[p.n]&&ov[p.n]!==p.d)c.changed++});for(const k in c)$("#c-"+k).textContent=c[k]}
function card(p){const e=document.createElement("div");e.className="c "+dec(p);e.dataset.n=p.n;e.tabIndex=0;
 const img=p.thumb?`<img loading="lazy" src="${p.thumb}" alt="">`:`<div class="ph">no preview</div>`;
 e.innerHTML=(p.group?`<span class="g" title="show this group">G${p.group}</span>`:"")+img+
 `<div class="m"><div class="t">#${p.n} · ${p.day} ${p.time}</div><div class="nm" title="${esc(p.name)}">${esc(p.name)}</div>`+
 `<div class="why">${esc(p.why)}</div>`+(ov[p.n]&&ov[p.n]!==p.d?`<div class="ch">changed by you (was ${lab(p.d)})</div>`:"")+
 `<div class="b"><button class="k ${dec(p)=="keep"?"on":""}">Keep</button><button class="y ${dec(p)=="maybe"?"on":""}">Maybe</button><button class="s ${dec(p)=="set_aside"?"on":""}">Set aside</button></div></div>`;
 e.querySelector(".k").onclick=()=>set(p,"keep");e.querySelector(".y").onclick=()=>set(p,"maybe");e.querySelector(".s").onclick=()=>set(p,"set_aside");
 const i=e.querySelector("img");if(i)i.onclick=()=>zoom(p);
 const g=e.querySelector(".g");if(g)g.onclick=()=>{G=G===p.group?null:p.group;draw()};
 e.onkeydown=ev=>{const k=ev.key.toLowerCase();if(k=="k")set(p,"keep");if(k=="m")set(p,"maybe");if(k=="s")set(p,"set_aside")};
 e.onmouseenter=()=>e.focus({preventScroll:true});return e}
const lab=d=>({keep:"Keep",maybe:"Maybe",set_aside:"Set aside"})[d];
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"})[c]);
function set(p,d){if(d===p.d)delete ov[p.n];else ov[p.n]=d;save();const old=document.querySelector(`.c[data-n="${p.n}"]`);
 if(old){const n=card(p);old.replaceWith(n);n.focus({preventScroll:true})}counts()}
function draw(){const day=$("#day").value,only=$("#grp").checked;const g=$("#grid");g.innerHTML="";const frag=document.createDocumentFragment();
 D.photos.filter(p=>(F=="all"||(F=="changed"?(ov[p.n]&&ov[p.n]!==p.d):dec(p)==F))&&(!day||p.day==day)&&(!only||p.group)&&(G==null||p.group==G))
  .forEach(p=>frag.append(card(p)));g.append(frag);counts()}
function zoom(p){const z=$("#zoom");z.querySelector("img").src=p.thumb;
 z.querySelector("p").innerHTML=`#${p.n} ${esc(p.name)} · ${lab(dec(p))} · ${esc(p.why)} · <a href="${p.link}" target="_blank" rel="noopener">open original${D.backend==="immich"?" in Immich":""}</a>`;
 z.style.display="grid"}
$("#zoom").onclick=e=>{if(e.target.tagName!="A")$("#zoom").style.display="none"};
document.querySelectorAll(".pill").forEach(b=>b.onclick=()=>{document.querySelectorAll(".pill").forEach(x=>x.classList.remove("on"));b.classList.add("on");F=b.dataset.f;draw()});
$("#day").onchange=draw;$("#grp").onchange=draw;
$("#copy").onclick=()=>{const t=D.photos.filter(p=>dec(p)=="keep").map(p=>p.name).join("\n");
 navigator.clipboard.writeText(t).then(()=>$("#copy").textContent="Copied "+t.split("\n").filter(Boolean).length,()=>alert(t))};
$("#exp").onclick=()=>{const out={run:D.id,decisions:{}};D.photos.forEach(p=>out.decisions[p.n]=dec(p));
 const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(out)],{type:"application/json"}));
 a.download=`review-${D.id}.json`;a.click()};
draw();
</script></body></html>
"""
