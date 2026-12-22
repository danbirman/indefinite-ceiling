"""Score rule v2 on NOAA's public archive of airport reports (no key needed):
  python -m forecast.backtest_v2 --cache /tmp/isd     # about 370 MB
  python -m forecast.backtest_v2 --recent             # days after NOAA's archive ends
Prints the tables in backtest/v2.md. Development years are Jan 2013 to Oct
2023. Held-out days start Nov 2023; v1 and persistence there come from
backtest/days.json, so v1 is scored exactly as the first backtest scored it."""
import argparse
import csv
import json
import pathlib
import re
import urllib.request
from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta, timezone

from . import data
from .backtest import ROOT, season, stats
from .rule import PT, airport_truth, features, predict as predict_v1, verify_time
from .rule_v2 import predict as predict_v2

BUCKET = "https://noaa-global-hourly-pds.s3.amazonaws.com"
IDS = {"SFO": "72494023234", "OAK": "72493023230", "SAC": "72483023232", "HAF": "72064600228"}
HELD_OUT = date(2023, 11, 1)


def _num(field, missing, scale):
    v = (field or missing).split(",")[0]
    return None if v.lstrip("+") == missing else float(v) / scale


def parse(path):
    out = []
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            if r["REPORT_TYPE"].strip() not in ("FM-15", "FM-16"):  # hourly and special METARs
                continue
            m = re.search(r"(METAR|SPECI)\s.*", r["REM"])
            body = (m.group(0) if m else r["REM"]).split(" RMK")[0]
            t, d = _num(r["TMP"], "9999", 10), _num(r["DEW"], "9999", 10)
            alt = _num(r.get("MA1"), "99999", 10)
            out.append({"t": datetime.fromisoformat(r["DATE"]).replace(tzinfo=timezone.utc),
                        "tmpf": None if t is None else t * 1.8 + 32,
                        "dwpf": None if d is None else d * 1.8 + 32,
                        "mslp": _num(r["SLP"], "99999", 10),
                        "alti": None if alt is None else alt / 33.8639,
                        "vsby": _num(r["VIS"], "999999", 1609.34),
                        "layers": [(c, float(h) * 100) for c, h in
                                   re.findall(r"\b(FEW|SCT|BKN|OVC|VV)(\d{3})", body)]})
    return out


def load(cache, y0, y1):
    cache.mkdir(parents=True, exist_ok=True)
    met = {}
    for s, i in IDS.items():
        met[s] = []
        for y in range(y0, y1 + 1):
            f = cache / f"{s}-{y}.csv"
            if not f.exists():
                urllib.request.urlretrieve(f"{BUCKET}/{y}/{i}.csv", f)
            met[s] += parse(f)
        met[s].sort(key=lambda o: o["t"])
    return met


def table(rows):
    print("| forecast | accuracy | fog days caught | false alarms | CSI |\n|---|---|---|---|---|")
    for i, name in enumerate(("v1", "persistence", "v2", "always clear"), 1):
        s = stats([(r[i], r[0]) for r in rows])
        print(f"| {name} | {s['accuracy']} | {s['pod']} | {s['far'] if s['far'] is not None else ''} | {s['csi']} |")
    print()


def recent(after="2025-08-25"):
    """The same check on days.json days NOAA's archive does not reach, from IEM."""
    days = [r for r in json.loads((ROOT / "backtest" / "days.json").read_text()) if r["date"] >= after]
    lo, end = date.fromisoformat(after), date.fromisoformat(days[-1]["date"])
    groups = {}
    while lo <= end:
        hi = min(lo + timedelta(days=60), end + timedelta(days=1))
        t0, t1 = (datetime.combine(x, time(0), timezone.utc) for x in (lo - timedelta(days=1), hi + timedelta(days=1)))
        met = data.fetch_metars(t0, t1, ["SFO", "HAF", "OAK"])
        for r in days:
            d = date.fromisoformat(r["date"])
            if not lo <= d < hi:
                continue
            v2 = predict_v2(met, datetime.combine(d, time(4, 15), PT).astimezone(timezone.utc))
            name = "winter 2025-26" if "2025-11" <= r["date"] < "2026-05" else \
                   "Nov to Dec 12 2026" if r["date"] >= "2026-11" else "Aug 25 to Oct 2025, May to Oct 2026"
            for pos in v2:
                x = r[pos]
                if x["truth"] is not None:
                    groups.setdefault((pos, name), []).append((x["truth"], x["fog"], x["persist"], v2[pos], False))
        lo = hi
    for key, rows in groups.items():
        print("###", ", ".join(key), f"({len(rows)} days, {sum(r[0] for r in rows)} foggy)\n")
        table(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="/tmp/isd")
    ap.add_argument("--recent", action="store_true")
    a = ap.parse_args()
    if a.recent:
        return recent()
    met = load(pathlib.Path(a.cache), 2013, 2025)
    times = {s: [o["t"] for o in v] for s, v in met.items()}
    first = {r["date"]: r for r in json.loads((ROOT / "backtest" / "days.json").read_text())}
    last = min(v[-1] for v in times.values()).date() - timedelta(days=1)
    groups, d, agree, shared = {}, date(2013, 1, 3), 0, 0
    while d <= last:
        issue = datetime.combine(d, time(4, 15), PT).astimezone(timezone.utc)
        w = {s: met[s][bisect_left(times[s], issue - timedelta(hours=6)):
                       bisect_right(times[s], issue + timedelta(hours=18))] for s in met}
        old, f, v2 = first.get(d.isoformat()), features(w, [], issue), predict_v2(w, issue)
        for pos in ("grandview", "eaglespoint"):
            truth = airport_truth(w, verify_time(d, pos))
            if truth is None:
                continue
            c = f["lowest_ceiling_ft"]
            v1, persist = predict_v1(f, pos)["fog"], c is not None and c <= 1800
            if d >= HELD_OUT:
                v1, persist = old[pos]["fog"], old[pos]["persist"]
                shared += 1
                agree += truth == old[pos]["truth"]
            half = "held out" if d >= HELD_OUT else "development, v1 without its balloon point"
            groups.setdefault((pos, season(d), half), []).append((truth, v1, persist, v2[pos], False))
        d += timedelta(days=1)
    print(f"verdicts agree with days.json: {agree} of {shared}; last day {last}\n")
    for key, rows in groups.items():
        print("###", ", ".join(key), f"({len(rows)} days, {sum(r[0] for r in rows)} foggy)\n")
        table(rows)


if __name__ == "__main__":
    main()
