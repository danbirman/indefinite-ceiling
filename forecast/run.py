"""Daily job. Issues today's prediction (once, never overwritten), scores any
prediction whose verify time has passed, and rebuilds the public ledger."""
import argparse
import json
import pathlib
from datetime import datetime, timedelta, timezone

from . import data
from .rule import PT, POSITIONS, RULE_VERSION, airport_truth, features, predict, verify_time
from .page import build_page

ROOT = pathlib.Path(__file__).resolve().parent.parent
PRED = ROOT / "predictions"
OUT = ROOT / "outcomes"


def issue(now, dry=False):
    day = now.astimezone(PT).date()
    path = PRED / f"{day.isoformat()}.json"
    if path.exists() and not dry:
        print(f"{path.name} already issued; predictions are never rewritten")
        return None
    if now.astimezone(PT).hour >= 7 and not dry:
        print("past 7am Pacific; too late to issue an honest dawn prediction")
        return None
    metars = data.fetch_metars(now - timedelta(hours=6), now + timedelta(hours=1))
    snd = data.fetch_soundings(now - timedelta(hours=40), now)
    if not snd:
        s = data.fetch_latest_sounding_json(now - timedelta(hours=2))
        snd = [s] if s else []
    f = features(metars, snd, now)
    rec = {"date": day.isoformat(), "rule": RULE_VERSION, "inputs": f, "predictions": {}}
    for pos, p in POSITIONS.items():
        rec["predictions"][pos] = {
            "question": p["question"],
            "verify_utc": verify_time(day, pos).isoformat(),
            **predict(f, pos),
        }
    if dry:
        print(json.dumps(rec, indent=2))
        return None
    PRED.mkdir(exist_ok=True)
    path.write_text(json.dumps(rec, indent=2) + "\n")
    print(f"issued {path.name}")
    return path


def score_pending(now):
    OUT.mkdir(exist_ok=True)
    for p in sorted(PRED.glob("*.json")):
        o = OUT / p.name
        rec = json.loads(p.read_text())
        done = json.loads(o.read_text()) if o.exists() else {"date": rec["date"], "airport_proxy": {}}
        changed = False
        for pos, pr in rec["predictions"].items():
            if pos in done["airport_proxy"]:
                continue
            vt = datetime.fromisoformat(pr["verify_utc"])
            if now < vt + timedelta(hours=1):
                continue
            m = data.fetch_metars(vt - timedelta(hours=1), vt + timedelta(hours=2), ["SFO", "HAF"])
            done["airport_proxy"][pos] = airport_truth(m, vt)
            changed = True
        if changed:
            o.write_text(json.dumps(done, indent=2) + "\n")
            print(f"scored {o.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true",
                    help="print a prediction for right now; write nothing")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    if a.dry:
        issue(now, dry=True)
        return
    issue(now)
    score_pending(now)
    build_page(ROOT)


if __name__ == "__main__":
    main()
