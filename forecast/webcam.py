"""Webcam scoring: an automatic eye at each verify time.

The cameras are ALERTCalifornia wildfire cameras (UC San Diego). They pan and
tilt, but each rests on a home preset most of the time. Every frame prints the
camera's pan, tilt and zoom in its black information bar, so a frame is used
only when that printed text matches, pixel for pixel, the bar on the clear
frame the boxes were drawn on (forecast/refs/). The published metadata lags
the frames, so the bar is the honest check.

Measure: edge energy (mean absolute difference between neighbouring pixels)
inside a box on the target, minus the same inside a box of empty sky nearby.
The sky box carries sensor noise and JPEG grain, which rise at dawn; taking it
away leaves the detail that belongs to the landmark. Fog erases that detail.

    ratio = (target - sky) / (clear_target - clear_sky)
A camera can be nudged for good. "aims" lists every resting aim we have checked,
each with its own bar image and how far the view moved in pixels.

    ratio >= PARTIAL_AT -> clear;  >= SOCKED_AT -> partial;  else socked

Grand View has a second sensor: Sutro Tower's own base camera at 254 m. If the
rooftops a kilometre below it vanish, the camera is in cloud, so the top of
the tower (555 m) is too. That can only ever say "socked".

Its third is a backup on Mt Tam (750 m, above most fog), used only when Nichol
Knob gives no verdict or to hold back a fog verdict it contradicts. The mast is a few pixels wide there, so the test is
whether its column stands out from the columns of sky beside it (mast_line()).
It has been checked on one clear dawn and never in fog, so it can only ever
say "clear": not finding the mast there means nothing yet.

Dan's photo in photos.csv always outranks this. Full frames, information bar
and logos intact, are archived in evidence/ as ALERTCalifornia's crediting
rules ask; credit "ALERTCalifornia | UC San Diego".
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
AC_FRAME = "https://cameras.alertcalifornia.org/public-camera-data/{id}/latest-frame.jpg"
CREDIT = "ALERTCalifornia | UC San Diego"

PARTIAL_AT = 0.4   # on the light-corrected ratio, see judge()
SOCKED_AT = 0.2
GUARD_GONE = 0.25
NIGHT_CHROMA = 3   # mean colour spread; night-mode frames are grey (0.2), dawn ones 14+
LIGHT_ABOVE = 60   # a street light is this much brighter than the frame around it...
MIN_LIGHT_PX = 500  # ...and lights below the camera fill this many pixels
GRAIN = 0.25       # patches of empty sky differ by about this share of their own edge energy (2 sd)
MIN_SKY_BRIGHTNESS = 50  # 0-255; darker than this at the sky box: wait for light
MAST_SEEN = 5      # sd by which the mast's column is darker than sky; Nichol Knob needs edge detail as well
BACKUP_SEEN = 5.5  # Mt Tam has no second test; 1 of 900 patches of sky passed on Dec 25 2026, a cloud edge
CAPTURE_EARLY = timedelta(minutes=5)
LAST_SHOTS = {}  # pos -> shots from the latest attempt, for the job log
CAPTURE_LATE = timedelta(minutes=50)  # 7am is before sunrise in winter
# After sunset the light only gets worse, and city lights read as detail
# (Dec 17 2026: a frame 34 minutes after sunset scored "clear" off street lights).
LATE = {"eaglespoint": timedelta(minutes=15)}


def late_for(pos):
    return LATE.get(pos, CAPTURE_LATE)


def _px(x0, y0, x1, y1, w=1920, h=1080):
    return (round(x0 / w, 4), round(y0 / h, 4), round(x1 / w, 4), round(y1 / h, 4))


# Boxes drawn on frames of Dec 13 2026, 10:28 to 10:47 PST (clear, hazy).
# ref = (target - sky) edge energy on those frames.
# bar = x range (pixels, y 1048 to 1078) of the "X:.. Y:.. Z:.." text.
NICHOL = {"id": "nicholknob-cam01", "where": "Nichol Knob, Richmond, 19 km NE of Sutro",
          "preset": "X:-154.37 Y:-10.25 Z:1.0", "bar": (375, 720),
          # Dec 15 2026, 4:08pm: an operator re-aimed it by 0.02 degrees and it
          # has rested there since. The view moved 2 px left and 10 px up.
          "aims": [("nicholknob-cam01-bar.png", (0, 0)),
                   ("nicholknob-cam01-bar-dec15.png", (-2, -10))]}
SUTRO2 = {"id": "sutrotower-cam02", "where": "Sutro Tower base, 254 m, looking at the Golden Gate",
          "preset": "X:-18.60 Y:-2.73 Z:1.0", "bar": (296, 547)}
MTTAM = {"id": "mttam-cam01", "where": "Mt Tam, 750 m, looking south over the fog",
         "preset": "X:+163.10 Y:-4.75 Z:1.4", "bar": (390, 690)}
REFS = pathlib.Path(__file__).resolve().parent / "refs"
BAR_Y = (1048, 1078)
BAR_TOL = 2.0  # mean abs grey-level difference; same text scores ~0.05, other text ~10
# Guards, measured on the frame shrunk 4x so dawn sensor noise drops out:
#   near = foreground a few hundred metres from Nichol Knob. If it is gone the
#          camera itself sits in fog and can say nothing about Sutro.
#   far  = Mt Tam and the Marin Headlands from Sutro's base. If the rooftops
#          below the camera vanish but this ridge stays, the fog is BELOW the
#          camera (Dec 15 2026 dawn: a sea of cloud under Sutro), not around it.
NICHOL_NEAR = {"near": _px(1040, 540, 1300, 680), "guard_sky": _px(800, 100, 1100, 200), "near_ref": 4.39}
SUTRO2_FAR = {"far": _px(200, 430, 1100, 530), "guard_sky": _px(1100, 300, 1400, 400), "far_ref": 4.90}
CAMS = {
    "grandview": [
        {**NICHOL, **NICHOL_NEAR, "role": "target", "roi": _px(745, 236, 770, 262),
         "sky": _px(800, 236, 825, 262), "ref": 1.17,
         "mast": _px(753, 240, 764, 257)},
        {**SUTRO2, **SUTRO2_FAR, "role": "in_cloud", "roi": _px(1300, 620, 1500, 720),
         "sky": _px(1100, 420, 1150, 484), "ref": 27.0},
        # Found at x 511 by day and 514 to 515 at dawn, Dec 22 and 25 2026.
        {**MTTAM, "role": "backup", "mast": _px(506, 379, 517, 393)},
    ],
    "eaglespoint": [
        {**SUTRO2, **SUTRO2_FAR, "role": "target", "roi": _px(995, 488, 1045, 552),
         "sky": _px(1100, 420, 1150, 484), "ref": 6.47},
    ],
}


def _get(url, tries=3, timeout=40):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(4 * (i + 1))
    raise RuntimeError(f"fetch failed: {url}: {last}")


def aimed(img_bytes, cam):
    """cam with its boxes moved to fit this frame, or None if the frame's
    information bar shows none of the aims we have checked."""
    from PIL import Image, ImageChops
    im = _gray(img_bytes)
    if im.size != (1920, 1080):
        return None
    x0, x1 = cam["bar"]
    bar = im.crop((x0, BAR_Y[0], x1, BAR_Y[1]))
    for name, (dx, dy) in cam.get("aims") or [(f"{cam['id']}-bar.png", (0, 0))]:
        ref = Image.open(REFS / name).convert("L")
        d = ImageChops.difference(bar, ref).histogram()
        if sum(i * n for i, n in enumerate(d)) / max(sum(d), 1) <= BAR_TOL:
            move = _px(dx, dy, dx, dy)
            return {**cam, **{k: tuple(v + m for v, m in zip(cam[k], move))
                              for k in ("roi", "sky", "near", "far", "guard_sky", "mast") if k in cam}}
    return None


def on_preset(img_bytes, cam):
    """True if the frame's information bar shows a known resting aim."""
    return aimed(img_bytes, cam) is not None


def night_mode(img_bytes):
    """True for the grey infrared frames the cameras send before daylight."""
    from PIL import Image
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = im.size
    # skip the logos and the information bar
    im = im.crop((0, h // 6, w, int(h * 0.95))).resize((160, 90), Image.BOX)
    px = list(im.getdata())
    return sum(max(p) - min(p) for p in px) / len(px) < NIGHT_CHROMA


def lights_below(img_bytes):
    """True if street lights show in the band of rooftops under Sutro's base."""
    im = _gray(img_bytes)
    w, h = im.size
    hist = im.crop((0, int(0.52 * h), w, int(0.73 * h))).histogram()
    half, seen, median = sum(hist) / 2, 0, 0
    for median, n in enumerate(hist):
        seen += n
        if seen >= half:
            break
    return sum(hist[median + LIGHT_ABOVE + 1:]) >= MIN_LIGHT_PX


def _gray(b):
    from PIL import Image  # installed in Actions; the forecast itself stays stdlib-only
    return Image.open(io.BytesIO(b)).convert("L")


def measure(img_bytes, roi, shrink=1):
    """Brightness, contrast and edge energy inside roi (fractions of frame),
    optionally after shrinking the box by an integer factor."""
    from PIL import Image
    im = _gray(img_bytes)
    w, h = im.size
    x0, y0, x1, y1 = roi
    box = im.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
    if shrink > 1:
        box = box.resize((max(2, box.width // shrink), max(2, box.height // shrink)), Image.BOX)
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


def mast_line(img_bytes, box, reach=80):
    """How many standard deviations darker than its neighbours the mast's
    column is, against the same measure on the sky either side.

    Averaging each column over the mast's height cancels sensor grain, which
    is random, and keeps the mast, which is a straight vertical line."""
    im = _gray(img_bytes)
    w, h = im.size
    x0, y0, x1, y1 = (round(v * n) for v, n in zip(box, (w, h, w, h)))
    left = x0 - reach
    strip = im.crop((left - 6, y0, x1 + reach + 6, y1))
    sw, sh = strip.size
    px = list(strip.getdata())
    col = [sum(px[x::sw]) / sh for x in range(sw)]
    dip = [(sum(col[i - 6:i - 2]) + sum(col[i + 3:i + 7])) / 8 - col[i] for i in range(6, sw - 6)]
    a, b = x0 - left, x1 - left
    sky = dip[:a - 7] + dip[b + 7:]  # the mast darkens its close neighbours' baseline
    mean = sum(sky) / len(sky)
    sd = (sum((d - mean) ** 2 for d in sky) / len(sky)) ** 0.5
    return max(dip[a:b]) / max(sd, 0.1)


def judge(img_bytes, cam):
    """(verdict or None, ratio or None, note)."""
    if cam.get("role") == "backup":
        m = mast_line(img_bytes, cam["mast"])
        if m >= BACKUP_SEEN:
            return "clear", None, f"mast stands out from the sky, {m:.1f} sd"
        return None, None, f"mast not found ({m:.1f} sd); never checked in fog, so no verdict"
    t, s = measure(img_bytes, cam["roi"]), measure(img_bytes, cam["sky"])
    if s["brightness"] < MIN_SKY_BRIGHTNESS:
        return None, None, f"too dark (sky {s['brightness']})"
    if cam.get("role") == "target" and night_mode(img_bytes):
        return None, None, "night mode: too dark to see the landmark, or to call it hidden"
    r = (t["edges"] - s["edges"]) / cam["ref"]
    note = f"target {t['edges']}, sky {s['edges']}"
    g = measure(img_bytes, cam["guard_sky"], 4)["edges"] if "guard_sky" in cam else 0
    light = 1.0
    if "near" in cam:
        nr = (measure(img_bytes, cam["near"], 4)["edges"] - g) / cam["near_ref"]
        if nr < GUARD_GONE:
            return None, round(r, 2), f"camera itself in fog (foreground {nr:.2f}); {note}"
        light = min(light, nr)
    if "far" in cam:
        fr = (measure(img_bytes, cam["far"], 4)["edges"] - g) / cam["far_ref"]
        if cam["role"] == "in_cloud":
            # No light correction here: this camera only ever answers "in cloud".
            if r >= SOCKED_AT:
                return "clear", round(r, 2), f"rooftops below visible; {note}"
            if fr >= GUARD_GONE:
                return None, round(r, 2), f"fog below the camera, Marin ridge visible ({fr:.2f}); {note}"
            if lights_below(img_bytes):
                # Dec 21 2026, before dawn: wet lens, dark hills, city lights plain.
                return None, round(r, 2), f"city lights below visible, so the camera is not in cloud; {note}"
            return "socked", round(r, 2), f"camera in cloud: rooftops and Marin ridge gone ({fr:.2f}); {note}"
        if fr < GUARD_GONE:
            return None, round(r, 2), f"Marin ridge gone ({fr:.2f}): camera in cloud or too dim to judge; {note}"
        light = min(light, fr)
    # Dawn and dusk flatten everything, not just the landmark. The guard box
    # loses detail with the light too, so divide by it: clear at dusk on
    # Dec 15 2026 read 0.30 raw and 0.53 corrected.
    if cam["ref"] * light < GRAIN * s["edges"]:
        # Dec 24 2026, 7:03am: ridges sharp under high cloud, but sensor grain
        # swamped the thin mast and the scorer called it socked. Wait for light.
        return None, round(r / light, 2), f"too grainy to tell a clear landmark from a hidden one; {note}, light {light:.2f}"
    r = r / light
    note += f", light {light:.2f}" if light < 1 else ""
    v = "clear" if r >= PARTIAL_AT else "partial" if r >= SOCKED_AT else "socked"
    if v != "socked" and "mast" in cam:
        # Dec 25 2026, 7:04am: grain alone passed for detail in 5 of 27 patches
        # of empty sky, so the detail has to line up as a mast.
        m = mast_line(img_bytes, cam["mast"])
        if m < MAST_SEEN:
            return None, round(r, 2), f"detail but no mast line ({m:.1f} sd), so it may be grain; {note}"
        note += f", mast line {m:.1f} sd"
    return v, round(r, 2), note


def combine(shots):
    """In-cloud sensor can force socked; otherwise the target cameras decide
    (median, ties go foggier). A backup that sees the landmark settles it when
    no target could say, and holds back a verdict of fog it contradicts."""
    seen = any(s.get("role") == "backup" and s.get("verdict") == "clear" for s in shots)
    order = ["clear", "partial", "socked"]
    vs = sorted(order.index(s["verdict"]) for s in shots
                if s.get("role") == "target" and s.get("verdict"))
    if any(s.get("role") == "in_cloud" and s.get("verdict") == "socked" for s in shots):
        v = "socked"
    else:
        v = order[vs[len(vs) // 2]] if vs else None
    if not seen:
        return v
    # Dec 25 2026, 7:48am: a small cloud on Nichol Knob's 19 km line of sight
    # hid the mast there while Mt Tam still saw it. Look again later.
    return "clear" if v in (None, "clear") else None


# Unsettled attempts seen by this process, per position: (|offset|, now, shots, frames).
# When a window closes with no verdict, the attempt nearest the verify time is
# the one recorded, so the ledger shows the 7am frame and not the 7:50 one.
NEAREST = {}


def capture(day, pos, vt, now):
    """Returns an outcome dict when this position is settled (scored, or its
    window closed), else None so a later run tries again."""
    if now < vt - CAPTURE_EARLY or now > vt + late_for(pos) + timedelta(minutes=20):
        return None  # not yet, or long gone: a frame from now would describe the wrong moment
    closing = now > vt + late_for(pos)
    cams = CAMS.get(pos, [])
    if not cams:
        return None
    shots, frames = [], {}
    for cam in cams:
        rec = {"cam": cam["id"], "role": cam["role"], "where": cam["where"], "credit": CREDIT}
        try:
            b = frames.get(cam["id"]) or _get(AC_FRAME.format(id=cam["id"]))
            frames[cam["id"]] = b
            at = aimed(b, cam)
            rec["on_view"] = at is not None
            if not rec["on_view"]:
                rec["note"] = f"camera not on its home view ({cam['preset']})"
            else:
                rec["verdict"], rec["ratio"], rec["note"] = judge(b, at)
        except Exception as e:
            rec["note"] = f"error: {str(e)[:150]}"
        shots.append(rec)
    LAST_SHOTS[pos] = shots
    v = combine(shots)
    if v is None:
        gap = abs((now - vt).total_seconds())
        if pos not in NEAREST or gap < NEAREST[pos][0]:
            NEAREST[pos] = (gap, now, shots, frames)
        if not closing:
            return None  # dark, moved or down: try the next run
        _, now, shots, frames = NEAREST.pop(pos)
    else:
        NEAREST.pop(pos, None)
    for cid, b in frames.items():
        EVID.mkdir(exist_ok=True)
        f = EVID / f"{day}-{pos}-{cid}.jpg"
        f.write_bytes(b)
        thumb = None
        if any(r["cam"] == cid and r.get("on_view") for r in shots):
            try:
                thumb = save_thumb(b, f"{day}-{pos}-{cid}.jpg")
            except Exception as e:
                print("thumbnail failed", cid, e)
        for rec in shots:
            if rec["cam"] == cid:
                rec["frame"] = str(f.relative_to(ROOT))
                if thumb:
                    rec["thumb"] = thumb
    return {"verdict": v, "grabbed_utc": now.isoformat(),
            "offset_min": round((now - vt).total_seconds() / 60), "shots": shots}


def save_thumb(img_bytes, name, width=960):
    """Whole frame, scaled down, for the ledger page (GitHub Pages serves only
    docs/). Never cropped: the information bar and logos stay, as the
    credit rules ask. Returns the path relative to docs/."""
    from PIL import Image
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    im.thumbnail((width, width))
    d = ROOT / "docs" / "frames"
    d.mkdir(parents=True, exist_ok=True)
    im.save(d / name, "JPEG", quality=80, optimize=True, progressive=True)
    return f"frames/{name}"


def calibrate():
    """Grab every configured camera now, print what the scorer would say, and
    keep the frames in evidence/calibration for a look."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ")
    out = EVID / "calibration"
    out.mkdir(parents=True, exist_ok=True)
    for pos, cams in CAMS.items():
        for cam in cams:
            b = _get(AC_FRAME.format(id=cam["id"]))
            (out / f"{stamp}-{cam['id']}.jpg").write_bytes(b)
            at = aimed(b, cam)
            print(pos, cam["id"], cam["role"],
                  "on home view" if at else "OFF home view", judge(b, at or cam))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", action="store_true")
    if ap.parse_args().calibrate:
        calibrate()
