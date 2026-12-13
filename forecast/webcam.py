"""Webcam scoring: an automatic eye at each verify time.

At 7am (Grand View) and sunset (Eagle's Point) a GitHub Actions job grabs the
current frame from each public camera that sees the target, measures how much
detail survives inside a box drawn around the target (top of Sutro Tower, or
the Golden Gate's south tower), and compares it to the same box on a known
clear frame. Fog erases edges, so the ratio is the verdict:

    ratio >= PARTIAL_AT  -> clear
    ratio >= SOCKED_AT   -> partial
    below                -> socked

Dan's photo in photos.csv always outranks this. Frames used as evidence are
archived under evidence/ when the camera's terms allow it.

A camera with no clear reference yet ("ref_edges": None) is captured and
measured but not scored: that is calibration mode.
"""
import argparse
import io
import json
import pathlib
import time
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
EVID = ROOT / "evidence"
UA = {"User-Agent": "indefinite-ceiling fog study (github.com/danbirman/indefinite-ceiling)"}

PARTIAL_AT = 0.6
SOCKED_AT = 0.25
DARK = 18        # mean 0-255 brightness below this: too dark to judge
CAPTURE_EARLY = timedelta(minutes=10)
CAPTURE_LATE = timedelta(minutes=45)

# Each camera: url of the current still, roi = target box as fractions of the
# frame (x0, y0, x1, y1), ref_edges = edge score of that box on a clear frame.
# archive = the source's terms allow keeping frames (with credit).
CAMS = {
    "grandview": [],
    "eaglespoint": [],
}


def grab(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=40) as r:
                b = r.read()
            if len(b) > 2000:
                return b
            last = f"only {len(b)} bytes"
        except Exception as e:
            last = e
        time.sleep(4 * (i + 1))
    raise RuntimeError(f"grab failed: {url}: {last}")


def _gray(img_bytes):
    from PIL import Image  # installed in Actions; keeps the rest stdlib-only
    im = Image.open(io.BytesIO(img_bytes)).convert("L")
    return im


def measure(img_bytes, roi):
    """Brightness, contrast and edge energy inside roi. Edge energy is the mean
    absolute difference between neighbouring pixels: high for a crisp tower
    against sky, near zero inside fog."""
    im = _gray(img_bytes)
    w, h = im.size
    x0, y0, x1, y1 = roi
    box = im.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
    bw, bh = box.size
    px = list(box.getdata())
    n = len(px)
    mean = sum(px) / n
    std = (sum((p - mean) ** 2 for p in px) / n) ** 0.5
    e = cnt = 0
    for y in range(bh):
        row = px[y * bw:(y + 1) * bw]
        for x in range(bw - 1):
            e += abs(row[x + 1] - row[x])
            cnt += 1
        if y + 1 < bh:
            nxt = px[(y + 1) * bw:(y + 2) * bw]
            for x in range(bw):
                e += abs(nxt[x] - row[x])
                cnt += 1
    return {"brightness": round(mean, 1), "contrast": round(std, 1),
            "edges": round(e / max(cnt, 1), 3)}


def verdict(m, ref_edges):
    if m["brightness"] < DARK:
        return None, "too dark"
    if not ref_edges:
        return None, "uncalibrated"
    r = m["edges"] / ref_edges
    v = "clear" if r >= PARTIAL_AT else "partial" if r >= SOCKED_AT else "socked"
    return v, f"edge ratio {r:.2f}"


def combine(verdicts):
    """Several cams on one target: the median call wins; ties go foggier,
    since a camera can be fooled into clear by glare but rarely into fog."""
    order = ["clear", "partial", "socked"]
    vs = sorted(order.index(v) for v in verdicts if v)
    if not vs:
        return None
    return order[vs[len(vs) // 2]]


def capture(day, pos, vt, now, done):
    """Grab every cam for pos once its window opens; return the outcome dict
    or None if it is not time yet."""
    if not (vt - CAPTURE_EARLY <= now <= vt + CAPTURE_LATE):
        return None
    shots = []
    for cam in CAMS.get(pos, []):
        rec = {"cam": cam["id"], "credit": cam["credit"], "grabbed_utc": now.isoformat()}
        try:
            b = grab(cam["url"])
            m = measure(b, cam["roi"])
            v, why = verdict(m, cam.get("ref_edges"))
            rec.update(m, verdict=v, why=why)
            if cam.get("archive"):
                EVID.mkdir(exist_ok=True)
                f = EVID / f"{day}-{pos}-{cam['id']}.jpg"
                f.write_bytes(b)
                rec["frame"] = str(f.relative_to(ROOT))
        except Exception as e:
            rec["error"] = str(e)[:200]
        shots.append(rec)
    if not shots:
        return None
    return {"verdict": combine(s.get("verdict") for s in shots),
            "offset_min": round((now - vt).total_seconds() / 60), "shots": shots}


def calibrate():
    """Grab every configured cam now and print measurements. Run on a clear
    afternoon, then copy each edges value into that cam's ref_edges."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ")
    out = EVID / "calibration"
    out.mkdir(parents=True, exist_ok=True)
    for pos, cams in CAMS.items():
        for cam in cams:
            try:
                b = grab(cam["url"])
                (out / f"{stamp}-{cam['id']}.jpg").write_bytes(b)
                print(pos, cam["id"], json.dumps(measure(b, cam["roi"])))
            except Exception as e:
                print(pos, cam["id"], "FAILED", e)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", action="store_true")
    if ap.parse_args().calibrate:
        calibrate()
