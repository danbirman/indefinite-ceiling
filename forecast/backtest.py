"""Replay rule v1 on history with the same inputs the live job sees at 4:15am
Pacific, scored against the airport proxy. Writes backtest/summary.md."""
import argparse
import json
import pathlib
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from . import data
from .rule import PT, POSITIONS, airport_truth, features, predict, verify_time

ROOT = pathlib.Path(__file__).resolve().parent.parent


def months(start, end):
    d = date(start.year, start.month, 1)
    while d <= end:
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        yield d, min(nxt, end + timedelta(days=1))
        d = nxt


def season(d):
    return "winter (Nov to Apr)" if d.month in (11, 12, 1, 2, 3, 4) else "summer (May to Oct)"


def stats(rows):
    a = sum(1 for p, t in rows if p and t)
    b = sum(1 for p, t in rows if p and not t)
    c = sum(1 for p, t in rows if not p and t)
    d = sum(1 for p, t in rows if not p and not t)
    n = a + b + c + d
    return {"n": n, "fog_days": a + c, "hits": a, "false_alarms": b, "misses": c,
            "accuracy": round((a + d) / n, 3) if n else None,
            "pod": round(a / (a + c), 3) if a + c else None,
            "far": round(b / (a + b), 3) if a + b else None,
            "csi": round(a / (a + b + c), 3) if a + b + c else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-11-01")
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    start = date.fromisoformat(a.start)
    end = date.fromisoformat(a.end) if a.end else datetime.now(PT).date() - timedelta(days=1)
    days = []
    for m0, m1 in months(start, end):
        t0 = datetime.combine(m0, time(0), timezone.utc) - timedelta(days=2)
        t1 = datetime.combine(m1, time(0), timezone.utc) + timedelta(days=1)
        print("fetching", m0, flush=True)
        met = data.fetch_metars(t0, t1)
        snd = data.fetch_soundings(t0, t1)
        if not met.get("SFO") or not snd:
            print(f"WARNING {m0}: metar stations {list(met)}, soundings {len(snd)}", flush=True)
        d = m0
        while d < m1:
            issue = datetime.combine(d, time(4, 15), PT).astimezone(timezone.utc)
            f = features(met, snd, issue)
            row = {"date": d.isoformat(), "inputs": f}
            for pos in POSITIONS:
                pr = predict(f, pos)
                truth = airport_truth(met, verify_time(d, pos))
                # baseline: persistence, i.e. "fog later if low ceiling now"
                c = f.get("lowest_ceiling_ft")
                row[pos] = {"fog": pr["fog"], "points": pr["points"], "truth": truth,
                            "persist": c is not None and c <= 1800}
            days.append(row)
            d += timedelta(days=1)
    out = ROOT / "backtest"
    out.mkdir(exist_ok=True)
    (out / "days.json").write_text(json.dumps(days, indent=1, default=str))

    lines = [f"# Backtest, rule v1, {start} to {end}", "",
             "Truth is the airport proxy (ceiling at or below 1,800 ft or visibility 1 mile or less at Half Moon Bay or SFO near the verify time), not photographs.", ""]
    for pos, p in POSITIONS.items():
        lines += [f"## {p['name']}", "",
                  "| slice | days | fog days | rule acc | rule hit rate | rule false alarm | rule CSI | persistence acc | persistence CSI | always clear acc |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        groups = defaultdict(list)
        for r in days:
            x = r[pos]
            if x["truth"] is None:
                continue
            for g in ("all", season(date.fromisoformat(r["date"]))):
                groups[g].append(x)
        for g in ["all", "winter (Nov to Apr)", "summer (May to Oct)"]:
            xs = groups.get(g, [])
            if not xs:
                continue
            s = stats([(x["fog"], x["truth"]) for x in xs])
            ps = stats([(x["persist"], x["truth"]) for x in xs])
            clr = stats([(False, x["truth"]) for x in xs])
            lines.append(f"| {g} | {s['n']} | {s['fog_days']} | {s['accuracy']} | {s['pod']} | {s['far']} | {s['csi']} | {ps['accuracy']} | {ps['csi']} | {clr['accuracy']} |")
        # points calibration
        cal = defaultdict(lambda: [0, 0])
        for r in days:
            x = r[pos]
            if x["truth"] is None:
                continue
            cal[x["points"]][0] += 1
            cal[x["points"]][1] += bool(x["truth"])
        lines += ["", "| points | days | share foggy |", "|---|---|---|"]
        for k in sorted(cal):
            n, y = cal[k]
            lines.append(f"| {k} | {n} | {y / n:.0%} |")
        lines.append("")
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
