"""Daily job. Issues today's prediction (once, never overwritten), scores any
prediction whose verify time has passed, and rebuilds the public ledger."""
import argparse
import json
import pathlib
import time
from datetime import datetime, timedelta, timezone

from . import data, webcam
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


def score_webcams(now):
    """Grab webcam frames for any position whose verify time is now. Runs
    every few minutes around 7am and sunset; each position is captured once."""
    OUT.mkdir(exist_ok=True)
    for day in {(now - timedelta(hours=12)).astimezone(PT).date(), now.astimezone(PT).date()}:
        p = PRED / f"{day.isoformat()}.json"
        if not p.exists():
            continue
        rec = json.loads(p.read_text())
        o = OUT / p.name
        done = json.loads(o.read_text()) if o.exists() else {"date": rec["date"], "airport_proxy": {}}
        done.setdefault("webcam", {})
        changed = False
        for pos, pr in rec["predictions"].items():
            if pos in done["webcam"]:
                continue
            res = webcam.capture(rec["date"], pos, datetime.fromisoformat(pr["verify_utc"]), now)
            for sh in webcam.LAST_SHOTS.pop(pos, []):
                print(f"  {now:%H:%M}Z {pos} {sh['cam']} {sh.get('verdict')} {sh.get('note', '')}", flush=True)
            if res:
                done["webcam"][pos] = res
                changed = True
                print(f"webcam {rec['date']} {pos}: {res['verdict']}")
        if changed:
            o.write_text(json.dumps(done, indent=2) + "\n")


def webcam_waiting(now, deadline):
    """Earliest moment worth waking for: the opening of a webcam window not
    yet settled that opens before deadline. None if nothing is left."""
    best = None
    for day in {(now - timedelta(hours=12)).astimezone(PT).date(), now.astimezone(PT).date()}:
        p = PRED / f"{day.isoformat()}.json"
        if not p.exists():
            continue
        rec = json.loads(p.read_text())
        o = OUT / p.name
        done = json.loads(o.read_text()).get("webcam", {}) if o.exists() else {}
        for pos, pr in rec["predictions"].items():
            if pos in done or pos not in webcam.CAMS:
                continue
            vt = datetime.fromisoformat(pr["verify_utc"])
            opens = vt - webcam.CAPTURE_EARLY
            if now > vt + webcam.late_for(pos) + timedelta(minutes=20) or opens > deadline:
                continue
            best = opens if best is None else min(best, opens)
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true",
                    help="print a prediction for right now; write nothing")
    ap.add_argument("--webcam", action="store_true",
                    help="only grab webcam frames due now, then rebuild the ledger")
    ap.add_argument("--wait-hours", type=float, default=0,
                    help="with --webcam: stay up this long for windows that open later "
                         "(GitHub's scheduler skips slots, so one run must be enough)")
    ap.add_argument("--stop-hours", type=float, default=0,
                    help="with --webcam: hard stop after this long even inside an open "
                         "window, so the job commits before GitHub's timeout kills it")
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    if a.webcam:
        deadline = now + timedelta(hours=a.wait_hours)
        stop = now + timedelta(hours=a.stop_hours) if a.stop_hours else None
        while True:
            now = datetime.now(timezone.utc)
            score_webcams(now)
            nxt = webcam_waiting(now, deadline)
            if nxt is None:  # an open window is always seen through to its close
                break
            if stop and now >= stop:
                print("stop-hours reached; leaving the window to a later run", flush=True)
                break
            nap = max(60, min(300, (nxt - now).total_seconds()))
            print(f"waiting {nap:.0f}s for the next webcam window", flush=True)
            time.sleep(nap)
        build_page(ROOT)
        return
    if a.dry:
        issue(now, dry=True)
        return
    issue(now)
    score_pending(now)
    build_page(ROOT)


if __name__ == "__main__":
    main()
