"""Public weather data, all from the Iowa Environmental Mesonet (IEM) archive.

IEM mirrors NOAA METARs and radiosondes in near real time and keeps history,
so the live forecast and the backtest read the exact same source.
"""
import csv
import io
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

IEM = "https://mesonet.agron.iastate.edu"
UA = {"User-Agent": "indefinite-ceiling-forecast/1.0"}

# KSFO airport, KHAF Half Moon Bay (coastal), KSAC Sacramento Executive (valley)
STATIONS = ["SFO", "HAF", "SAC", "OAK"]


def _get(url, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # network hiccups: back off and retry
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"fetch failed: {url}: {last}")


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_metars(start, end, stations=STATIONS):
    """Return {station: [obs, ...]} sorted by time, UTC datetimes."""
    q = [("station", s) for s in stations]
    q += [("data", d) for d in ["tmpf", "dwpf", "mslp", "alti", "vsby",
                                "skyc1", "skyc2", "skyc3", "skyc4",
                                "skyl1", "skyl2", "skyl3", "skyl4"]]
    q += [("year1", start.year), ("month1", start.month), ("day1", start.day),
          ("hour1", start.hour), ("year2", end.year), ("month2", end.month),
          ("day2", end.day), ("hour2", end.hour),
          ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"),
          ("missing", "M"), ("trace", "T"), ("direct", "no"),
          ("report_type", "3"), ("report_type", "4")]
    text = _get(f"{IEM}/cgi-bin/request/asos.py?" + urllib.parse.urlencode(q))
    return parse_metar_csv(text)


def parse_metar_csv(text):
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        try:
            t = datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except (KeyError, ValueError):
            continue
        layers = []
        for i in range(1, 5):
            c, h = row.get(f"skyc{i}", "M"), _f(row.get(f"skyl{i}"))
            if c and c != "M":
                layers.append((c.strip(), h))
        ob = {
            "t": t,
            "tmpf": _f(row.get("tmpf")),
            "dwpf": _f(row.get("dwpf")),
            "mslp": _f(row.get("mslp")),
            "alti": _f(row.get("alti")),
            "vsby": _f(row.get("vsby")),
            "layers": layers,
        }
        out.setdefault(row["station"], []).append(ob)
    for v in out.values():
        v.sort(key=lambda o: o["t"])
    return out


def ceiling_ft(ob):
    """Lowest BKN, OVC or VV layer in feet, None if no ceiling."""
    hs = [h for c, h in ob["layers"] if c in ("BKN", "OVC", "VV") and h is not None]
    return min(hs) if hs else None


def slp_mb(ob):
    """Sea level pressure; fall back to altimeter setting when SLP is missing."""
    if ob["mslp"] is not None:
        return ob["mslp"]
    if ob["alti"] is not None:
        return ob["alti"] * 33.8639
    return None


def fetch_soundings(start, end, station="KOAK"):
    """Return [(valid_utc, [level, ...])], levels sorted by height."""
    q = {"station": station,
         "sts": start.strftime("%Y-%m-%dT%H:%MZ"),
         "ets": end.strftime("%Y-%m-%dT%H:%MZ")}
    text = _get(f"{IEM}/cgi-bin/request/raob.py?" + urllib.parse.urlencode(q))
    return parse_raob_csv(text)


def parse_raob_csv(text):
    prof = {}
    for row in csv.DictReader(io.StringIO(text)):
        ts = row.get("validUTC") or row.get("valid")
        if not ts:
            continue
        try:
            t = datetime.strptime(ts[:16], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        h, tc = _f(row.get("height_m")), _f(row.get("tmpc"))
        if h is None or tc is None:
            continue
        prof.setdefault(t, []).append({"h": h, "t": tc, "td": _f(row.get("dwpc"))})
    out = []
    for t, lv in sorted(prof.items()):
        lv.sort(key=lambda x: x["h"])
        out.append((t, lv))
    return out


def fetch_latest_sounding_json(before, station="KOAK"):
    """Live fallback: IEM JSON for the last 00Z or 12Z launch before `before`."""
    t = before.replace(minute=0, second=0, microsecond=0)
    t -= timedelta(hours=t.hour % 12)
    for _ in range(4):
        url = f"{IEM}/json/raob.py?" + urllib.parse.urlencode(
            {"ts": t.strftime("%Y%m%d%H%M"), "station": station})
        try:
            js = json.loads(_get(url, tries=2))
            profs = js.get("profiles") or []
            if profs and profs[0].get("profile"):
                lv = [{"h": _f(p.get("hght")), "t": _f(p.get("tmpc")), "td": _f(p.get("dwpc"))}
                      for p in profs[0]["profile"]]
                lv = sorted([x for x in lv if x["h"] is not None and x["t"] is not None],
                            key=lambda x: x["h"])
                if lv:
                    return t, lv
        except Exception:
            pass
        t -= timedelta(hours=12)
    return None
