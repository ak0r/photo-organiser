"""Find trips: runs of days away from home.

A photo votes "away" when its GPS is farther from home than home.radius_km, or,
with location off, when the camera recorded a UTC offset that differs from
home's. A day is away when away votes beat home votes. Consecutive away days,
allowing up to events.max_gap_days without any signal in between, form one trip.

Weak spots, said plainly in every proposal:
  * a trip inside home's time zone with location off is invisible;
  * neighbours in one time zone blur together when GPS is missing.
So a name is a suggestion; trips without GPS are never given a place name.

Confirmed events (yours) are stored in events.json next to the catalog and win
over anything detected later.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import geo
from .catalog import state_dir
from .config import parse_offset


def _day(item) -> date:
    return date.fromisoformat(item["local"][:10])


def _votes(item, home) -> int:
    """+1 away, -1 home, 0 unknown."""
    if item.get("lat") is not None and home["lat"] is not None:
        return 1 if geo.km(item["lat"], item["lon"], home["lat"], home["lon"]) > home["radius"] else -1
    if not item.get("tz_assumed") and item.get("offset") is not None and home["offset"] is not None:
        return 1 if item["offset"] != home["offset"] else -1
    return 0


def detect(catalog: dict, cfg: dict) -> list[dict]:
    h = cfg["home"]
    home = {"lat": h.get("latitude"), "lon": h.get("longitude"), "radius": float(h.get("radius_km") or 60),
            "offset": parse_offset(h.get("utc_offset"))}
    items = [i for i in catalog["items"] if i["date_source"] != "mtime"]
    by_day: dict[date, list] = defaultdict(list)
    for i in items:
        by_day[_day(i)].append(i)

    status: dict[date, str] = {}
    for d, its in by_day.items():
        v = [_votes(i, home) for i in its]
        away, homev = v.count(1), v.count(-1)
        status[d] = "away" if away > homev else ("home" if homev else "unknown")

    gap = int(cfg["events"]["max_gap_days"])
    runs: list[list[date]] = []
    for d in sorted(status):
        if status[d] != "away":
            continue
        if runs:
            last = runs[-1][-1]
            between = [last + timedelta(days=k) for k in range(1, (d - last).days)]
            if (d - last).days <= gap + 1 and all(status.get(b) != "home" for b in between):
                runs[-1].append(d)
                continue
        runs.append([d])

    home_cc = None
    if home["lat"] is not None:
        home_cc = h.get("country_code") or (geo.places([(home["lat"], home["lon"])])[0].get("cc"))

    events = []
    for run in runs:
        start, end = run[0], run[-1]
        day_items = [i for d in by_day if start <= d <= end for i in by_day[d]]
        t0 = min(i["ts"] for i in day_items)
        t1 = max(i["ts"] for i in day_items)
        members = [i for i in catalog["items"] if t0 <= i["ts"] <= t1]
        events.append(_describe(start, end, t0, t1, members, home_cc, cfg))
    return events


def _describe(start, end, t0, t1, members, home_cc, cfg) -> dict:
    coords = [(i["lat"], i["lon"]) for i in members if i.get("lat") is not None]
    sample = coords[:: max(1, len(coords) // 200)] if coords else []
    pl = geo.places(sample)
    cities = Counter(p.get("city") for p in pl if p.get("city"))
    ccs = Counter(p.get("cc") for p in pl if p.get("cc"))
    offsets = Counter(i["offset"] for i in members if not i.get("tz_assumed") and i.get("offset") is not None)
    cc = ccs.most_common(1)[0][0] if ccs else None
    country = geo.country_name(cc)
    city = cities.most_common(1)[0][0] if cities else None
    if cc and home_cc and cc != home_cc:
        label = geo.slug(country)
    else:
        label = geo.slug(city) if city else ""
    suggested = f"{start:%Y-%m}-{label}" if label else None
    if coords and not pl[0]:
        lat = sum(c[0] for c in coords) / len(coords)
        lon = sum(c[1] for c in coords) / len(coords)
        place = f"GPS around {lat:.3f}, {lon:.3f} (install reverse_geocoder for names)"
    elif city or country:
        place = ", ".join(x for x in [city, country] if x)
        if len(cities) > 1:
            place += f" (+{len(cities) - 1} more places)"
    else:
        off = offsets.most_common(1)[0][0] if offsets else None
        place = f"no location; clock at UTC{_fmt_off(off)}" if off is not None else "no location data"
    photos = sum(1 for i in members if i["kind"] == "photo")
    return {
        "id": f"{start.isoformat()}_{end.isoformat()}",
        "start": start.isoformat(), "end": end.isoformat(),
        "start_ts": t0, "end_ts": t1,
        "days": (end - start).days + 1,
        "photos": photos, "videos": len(members) - photos,
        "with_gps": len(coords),
        "place": place,
        "suggested_name": suggested,
        "needs_name": suggested is None,
        "small": len(members) < int(cfg["events"]["min_items"]),
        "status": "suggested",
    }


def _fmt_off(m):
    if m is None:
        return "?"
    s = "+" if m >= 0 else "-"
    m = abs(m)
    return f"{s}{m // 60:02d}:{m % 60:02d}"


# ---------------------------------------------------------------- stored events

def _path(root: Path) -> Path:
    return state_dir(root) / "events.json"


def load_saved(root: Path) -> list[dict]:
    p = _path(root)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def save(root: Path, events: list[dict]) -> None:
    _path(root).write_text(json.dumps(events, indent=1), encoding="utf-8")


def merged(root: Path, detected: list[dict]) -> list[dict]:
    """Saved decisions first; detected suggestions that don't overlap them."""
    saved = load_saved(root)
    decided = [e for e in saved if e["status"] in ("confirmed", "ignored")]
    out = list(decided)
    for e in detected:
        if any(not (e["end_ts"] < s["start_ts"] or e["start_ts"] > s["end_ts"]) for s in decided):
            continue
        out.append(e)
    out.sort(key=lambda e: e["start_ts"])
    save(root, out)
    return out


def check_name(name: str, cfg: dict) -> str | None:
    rx = cfg["layout"]["event_name_regex"]
    return None if re.match(rx, name) else f"'{name}' doesn't match the naming rule {rx} (e.g. 2026-04-japan)"


def set_status(root: Path, event_id: str, status: str, name: str | None = None) -> dict:
    events = load_saved(root)
    for e in events:
        if e["id"] == event_id:
            e["status"] = status
            if status == "confirmed":
                e["name"] = name or e.get("name") or e.get("suggested_name")
                if not e["name"]:
                    raise ValueError("this event has no suggested name; give one with --name")
            save(root, events)
            return e
    raise KeyError(f"no event with id {event_id}")


def add_manual(root: Path, name: str, start: str, end: str, cfg: dict) -> dict:
    off = parse_offset(cfg["home"].get("utc_offset")) or 0
    tz = timezone(timedelta(minutes=off))
    s = datetime.fromisoformat(start).replace(tzinfo=tz)
    e = (datetime.fromisoformat(end) + timedelta(days=1)).replace(tzinfo=tz) - timedelta(seconds=1)
    ev = {"id": f"{start}_{end}", "start": start, "end": end, "start_ts": s.timestamp(), "end_ts": e.timestamp(),
          "name": name, "status": "confirmed", "manual": True, "place": "added by you",
          "days": (e.date() - s.date()).days + 1}
    events = [x for x in load_saved(root) if x["id"] != ev["id"]]
    events.append(ev)
    events.sort(key=lambda x: x["start_ts"])
    save(root, events)
    return ev


def remove(root: Path, event_id: str) -> None:
    events = [x for x in load_saved(root) if x["id"] != event_id]
    save(root, events)
