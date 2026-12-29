#!/usr/bin/env python3
"""Build status.json for the Two Hand Tide Clock.

Fetches (server side, because neither source sends CORS headers):
  * Scottish Water near-real-time overflow feed (public, no key)
  * Met Office weather warnings RSS for Dumfries, Galloway, Lothian & Borders (region "dg")
  * Met Office inshore waters forecast, area 2 (Rattray Head to Berwick upon Tweed), for kayak mode (v2 page)

Writes a small status.json beside index.html. Standard library only.
The page decides the traffic-light colour itself, using its own settings,
so this script only gathers and tidies the data.
Run: python3 scripts/fetch_status.py [output path, default status.json]
"""
import datetime as dt
import json
import math
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

try:
    from zoneinfo import ZoneInfo
    LONDON = ZoneInfo("Europe/London")
except Exception:  # pragma: no cover
    LONDON = None

SW_URL = "https://api.scottishwater.co.uk/overflow-event-monitoring/v1/near-real-time"
MO_REGION = "dg"  # Dumfries, Galloway, Lothian & Borders
MO_URL = "https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/" + MO_REGION

IW_URL = "https://www.metoffice.gov.uk/weather/specialist-forecasts/coast-and-sea/inshore-waters-forecast"
IW_AREA = "Rattray Head to Berwick upon Tweed"

# Assets the clock tracks by default (the page's settings can track others,
# so we also keep every East Lothian asset and anything within NEARBY_KM).
TRACKED = [
    "GULLANE WWTW CSO",
    "NORTH BERWICK WESTER DUNES WWPS CSO",
    "NORTH BERWICK, FIDRA SPS CSO",
    "NORTH BERWICK, 1 MELBOURNE ROAD CSO",
    "NORTH BERWICK, TANTALLON TERRACE CSO",
]
EVENT_KEEP_H = 72  # recent overflow events kept per asset in "events" (start/end of each spill)
CENTRE = (56.04, -2.80)  # between Gullane and North Berwick
NEARBY_KM = 25
# Kayak mode (v2) also needs every overflow around the Firth of Forth, bridges to Fife Ness and Dunbar
FORTH_BOX = (55.90, -3.50, 56.32, -2.35)  # south, west, north, east


def in_forth(lat, lon):
    return FORTH_BOX[0] <= lat <= FORTH_BOX[2] and FORTH_BOX[1] <= lon <= FORTH_BOX[3]


UA = "tide-clock-status/1.0 (+https://github.com)"


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def now_iso():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def iso(s):
    """Scottish Water gives ISO UTC like 2026-10-23T09:55:00.000Z; normalise, '' -> None."""
    s = (s or "").strip()
    if not s:
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except ValueError:
        return s


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def parse_utc(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def build_events(o, old_events, now):
    """Recent spills for one asset, oldest first: [{start_utc, end_utc, ongoing}].

    The feed only carries the current and the previous event, so the events kept in the last
    status.json are merged in, the same spill matched by its start time. Spills that ended more
    than EVENT_KEEP_H hours ago are dropped. end_utc is null while a spill is ongoing (or when
    its end was never reported).
    """
    by_start = {}
    for e in old_events or []:
        if isinstance(e, dict) and parse_utc(e.get("start_utc")):
            by_start[e["start_utc"]] = {"start_utc": e["start_utc"], "end_utc": e.get("end_utc"), "ongoing": False}
    if o["prev_start_utc"] and parse_utc(o["prev_start_utc"]):
        by_start[o["prev_start_utc"]] = {"start_utc": o["prev_start_utc"], "end_utc": o["prev_end_utc"], "ongoing": False}
    overflowing = o["status_code"] == "OF"
    if o["start_utc"] and parse_utc(o["start_utc"]):
        end = None if overflowing else o["end_utc"]
        by_start[o["start_utc"]] = {"start_utc": o["start_utc"], "end_utc": end, "ongoing": overflowing}
    evs = sorted(by_start.values(), key=lambda e: parse_utc(e["start_utc"]))
    # an older spill with no end that the feed no longer reports has ended: cap it at the next spill's start
    for i, e in enumerate(evs):
        if not e["ongoing"] and not e["end_utc"] and i + 1 < len(evs):
            e["end_utc"] = evs[i + 1]["start_utc"]
            e["end_estimated"] = True
    cut = now - dt.timedelta(hours=EVENT_KEEP_H)
    keep = []
    for e in evs:
        end = parse_utc(e["end_utc"]) if e["end_utc"] else None
        if e["ongoing"] or end is None and parse_utc(e["start_utc"]) >= cut or end is not None and end >= cut:
            keep.append(e)
    return keep


def load_old_events(path):
    """asset_id (or name) -> events list from the previous status.json, if any."""
    try:
        with open(path) as f:
            old = json.load(f)
    except Exception:
        return {}
    out = {}
    for o in old.get("overflows") or []:
        if isinstance(o, dict) and isinstance(o.get("events"), list):
            out[o.get("asset_id") or o.get("asset_name")] = o["events"]
    return out


def fetch_overflows(old_events=None):
    raw = json.loads(get(SW_URL, timeout=120))
    rows = raw.get("results", [])
    out = []
    for r in rows:
        name = (r.get("ASSET_NAME") or "").strip()
        lat, lon = num(r.get("DISCHARGE_OVERFLOW_LOCATION_LATITUDE")), num(r.get("DISCHARGE_OVERFLOW_LOCATION_LONGITUDE"))
        near = lat is not None and lon is not None and (km(CENTRE, (lat, lon)) <= NEARBY_KM or in_forth(lat, lon))
        if not (name in TRACKED or r.get("LOCAL_AUTHORITY_NAME") == "East Lothian" or near):
            continue
        desc = (r.get("OVERFLOW_STATUS_DESCRIPTION") or "").strip()
        out.append({
            "asset_id": r.get("ASSET_ID"),
            "asset_name": name,
            "status_code": desc.split(" - ")[0] if " - " in desc else desc,
            "status": desc,
            "start_utc": iso(r.get("OVERFLOW_START_DATETIME")),
            "end_utc": iso(r.get("OVERFLOW_END_DATETIME")),
            "duration_min": num(r.get("OVERFLOW_DURATION_MIN")),
            "prev_start_utc": iso(r.get("OVERFLOW_START_DATETIME_PREVIOUS")),
            "prev_end_utc": iso(r.get("OVERFLOW_END_DATETIME_PREVIOUS")),
            "total_min_48h": num(r.get("TOTAL_OVERFLOWS_DURATION_MIN_PAST_48_HRS")) or 0,
            "last_transmitted_utc": iso(r.get("LAST_TRANSMITTED_DATETIME")),
            "receiving_water": (r.get("RECEIVING_WATER") or "").strip(),
            "local_authority": r.get("LOCAL_AUTHORITY_NAME"),
            "lat": lat,
            "lon": lon,
            "tracked": name in TRACKED,
        })
        o = out[-1]
        o["events"] = build_events(o, (old_events or {}).get(o["asset_id"] or name), dt.datetime.now(dt.timezone.utc))
    out.sort(key=lambda o: (not o["tracked"], o["asset_name"]))
    lu = raw.get("last_updated")
    if isinstance(lu, (int, float)):
        lu = dt.datetime.fromtimestamp(lu / 1000, dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    missing = [t for t in TRACKED if t not in {o["asset_name"] for o in out}]
    return out, lu, len(rows), missing


MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
VALID = re.compile(r"valid from (\d{4}) \w{3} (\d{1,2}) (\w{3}) to (\d{4}) \w{3} (\d{1,2}) (\w{3})")


def uk_time(hhmm, day, mon, ref):
    """'2000', '24', 'Oct' in UK local time -> ISO UTC. Year chosen nearest to ref."""
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            d = dt.datetime(y, MONTHS[mon], int(day), int(hhmm[:2]), int(hhmm[2:]))
        except (KeyError, ValueError):
            return None
        d = d.replace(tzinfo=LONDON) if LONDON else d.replace(tzinfo=dt.timezone.utc)
        if best is None or abs(d - ref) < abs(best - ref):
            best = d
    return best.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def fetch_warnings():
    root = ET.fromstring(get(MO_URL))
    ch = root.find("channel")
    pub = (ch.findtext("pubDate") or "").strip() if ch is not None else ""
    ref = dt.datetime.now(dt.timezone.utc)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        desc = (it.findtext("description") or "").strip()
        m = re.match(r"(Yellow|Amber|Red) warning of (.+?) affecting", title, re.I)
        level = m.group(1).lower() if m else ""
        wtype = m.group(2).strip().lower() if m else ""
        areas = []
        if ":" in desc:
            tail = desc.split(":", 1)[1]
            tail = tail.split(" valid from")[0]
            areas = [a.strip() for a in tail.split(",") if a.strip()]
        v = VALID.search(desc)
        vf = vt = None
        vtext = ""
        if v:
            vf = uk_time(v.group(1), v.group(2), v.group(3), ref)
            vt = uk_time(v.group(4), v.group(5), v.group(6), ref)
            vtext = desc[v.start():]
        out.append({
            "level": level, "type": wtype, "title": title, "areas": areas,
            "valid_from_utc": vf, "valid_to_utc": vt, "valid_text": vtext,
            "link": (it.findtext("link") or "").strip(),
        })
    return out, pub


def _txt(h):
    import html as _h
    return re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def fetch_inshore():
    """Met Office inshore waters forecast for IW_AREA, parsed from the public page."""
    req = urllib.request.Request(IW_URL, headers={"User-Agent": "Mozilla/5.0 (tide-clock-status)", "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=60) as r:
        s = r.read().decode("utf-8", "replace")
    issued = None
    m = re.search(r"Issued at:\s*(?:<[^>]+>\s*)*([0-9]{1,2}:[0-9]{2})\s*\(UTC\)\s*on\s*\w+\s+(\d{1,2})\s+(\w{3})\w*\s+(\d{4})", s)
    if m:
        try:
            t = dt.datetime.strptime("%s %s %s %s" % (m.group(2), m.group(3), m.group(4), m.group(1)), "%d %b %Y %H:%M")
            issued = t.replace(tzinfo=dt.timezone.utc).isoformat().replace("+00:00", "Z")
        except Exception:
            issued = None
    for sec in re.findall(r"<section[^>]*marine-card[^>]*>(.*?)</section>", s, re.S):
        h = re.search(r"<h2[^>]*>(.*?)</h2>", sec, re.S)
        if not h or IW_AREA.lower() not in _txt(h.group(1)).lower():
            continue
        out = {"area": _txt(h.group(1)), "issued_utc": issued, "warning": None, "forecast": {}, "outlook": {}}
        cc = re.search(r'card-content">\s*<p>(.*?)</p>', sec, re.S)
        if cc:
            out["warning"] = _txt(cc.group(1)) or None
        for key, cls in (("forecast", "forecast-block"), ("outlook", "outlook-block")):
            b = re.search(cls + r'.*?<dl>(.*?)</dl>', sec, re.S)
            if b:
                for dtx, ddx in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>", b.group(1), re.S):
                    k = _txt(dtx).lower().replace(" ", "_")
                    out[key][k] = _txt(ddx)
        if not out["forecast"]:
            raise ValueError("inshore area found but no forecast text")
        return out
    raise ValueError("inshore area not found: " + IW_AREA)


def load_old(path):
    try:
        with open(path) as f:
            old = json.load(f)
        return old if isinstance(old, dict) else {}
    except Exception:
        return {}


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "status.json"
    old = load_old(path)
    old_src = old.get("sources") if isinstance(old.get("sources"), dict) else {}
    status = {"schema": 1, "generated_utc": now_iso(), "sources": {}, "overflows": [], "warnings": []}

    def last_ok(name):
        """When this source last answered: now if it did, else whatever the previous file recorded."""
        o = old_src.get(name) or {}
        return o.get("last_ok_utc") or (o.get("fetched_utc") if o.get("ok") else None)

    try:
        ovs, lu, n, missing = fetch_overflows(load_old_events(path))
        # A tracked asset that has dropped out of the feed keeps its last known row until it returns.
        have = {o["asset_name"] for o in ovs}
        for o in old.get("overflows") or []:
            if isinstance(o, dict) and o.get("tracked") and o.get("asset_name") in missing and o["asset_name"] not in have:
                o = dict(o)
                o["carried_from_utc"] = o.get("carried_from_utc") or old.get("generated_utc")
                ovs.append(o)
        status["overflows"] = ovs
        status["sources"]["scottish_water"] = {"ok": True, "url": SW_URL, "feed_updated_utc": lu,
                                               "assets_in_feed": n, "tracked_missing": missing,
                                               "fetched_utc": now_iso(), "last_ok_utc": now_iso(), "error": None}
    except Exception as e:
        # Feed down: keep the last known overflow rows (they carry their own timestamps) until new data replaces them.
        status["overflows"] = [o for o in (old.get("overflows") or []) if isinstance(o, dict)]
        status["sources"]["scottish_water"] = {"ok": False, "url": SW_URL, "fetched_utc": now_iso(),
                                               "last_ok_utc": last_ok("scottish_water"),
                                               "carried": bool(status["overflows"]), "error": str(e)[:300]}
    try:
        ws, pub = fetch_warnings()
        status["warnings"] = ws
        status["sources"]["met_office"] = {"ok": True, "url": MO_URL, "region": "Dumfries, Galloway, Lothian & Borders",
                                           "feed_published": pub, "fetched_utc": now_iso(), "last_ok_utc": now_iso(), "error": None}
    except Exception as e:
        status["warnings"] = [w for w in (old.get("warnings") or []) if isinstance(w, dict)]
        status["sources"]["met_office"] = {"ok": False, "url": MO_URL, "fetched_utc": now_iso(),
                                           "last_ok_utc": last_ok("met_office"),
                                           "carried": bool(status["warnings"]), "error": str(e)[:300]}
    try:
        iw = fetch_inshore()
        iw.update({"ok": True, "url": IW_URL, "fetched_utc": now_iso(), "last_ok_utc": now_iso(), "error": None})
        status["inshore"] = iw
    except Exception as e:
        o = old.get("inshore") if isinstance(old.get("inshore"), dict) else {}
        o = dict(o)
        o.update({"ok": False, "url": IW_URL, "fetched_utc": now_iso(), "carried": bool(o.get("forecast")), "error": str(e)[:300]})
        status["inshore"] = o
    with open(path, "w") as f:
        json.dump(status, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    sw = status["sources"].get("scottish_water", {})
    mo = status["sources"].get("met_office", {})
    print("overflows:", len(status["overflows"]), "sw ok:", sw.get("ok"), "warnings:", len(status["warnings"]), "mo ok:", mo.get("ok"))
    # Exit 0 even on partial failure so the workflow still commits what it has.


if __name__ == "__main__":
    main()
