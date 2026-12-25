"""Turn one set of raw frames (filters x polarizer positions) into spectral
and polarization measurements.

    python -m camera.fogset frames  SET             list the frames, write SET/frames.csv
    python -m camera.fogset analyze SET             measure, write SET/analysis/
    python -m camera.fogset glare   H.CR2 V.CR2 --band 450 --roi x,y,w,h

See camera/README.md for the shooting order, folder layout and conventions.
"""
import argparse
import csv
import itertools
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

RAW_SUFFIXES = {".cr2", ".dng"}

# Shooting order: the 450 band first, and its first frame again at the end.
TRIPLET = ("H", "V", "D")
FULL = [(b, p) for b in ("450", "open", "550", "650", "850") for p in TRIPLET]
NO_850 = [(b, p) for b, p in FULL if b != "850"]
REPEAT = [("450", "H")]
SEQUENCES = {
    16: FULL + REPEAT,
    15: FULL,
    14: NO_850 + [("850", "H")] + REPEAT,  # one 850 frame, polarizer left on
    13: NO_850 + REPEAT,
    12: NO_850,
}
BANDS = ("450", "550", "650", "850", "open")

# Colour planes that carry each band. A 10nm band lands mainly in one Bayer
# colour. At 850nm the dyes are transparent, so all four photosites count.
CHANNELS = {
    "450": ("B",),
    "550": ("G1", "G2"),
    "650": ("R",),
    "850": ("R", "G1", "G2", "B"),
    "open": ("R", "G1", "G2", "B"),
}

DEFAULTS = {
    # Transmission axis in degrees, counterclockwise from horizontal, as seen
    # looking at the scene. If the 45 mark leans the other way, set D to 135.
    "pol_angles": {"H": 0, "V": 90, "D": 45},
    # Measured polarizer efficiency per band, (max-min)/(max+min) on fully
    # polarized light. null means it does not polarize there: only brightness
    # is reported. A missing band is treated as a perfect polarizer.
    "polarizer_efficiency": {},
    # Relative response of camera + lens + filter per band. Needed before the
    # bands can be compared as a true spectrum.
    "response": {},
    # Boxes to measure: name -> [x, y, w, h] in sensor pixels of the raw frame.
    "rois": {},
    "drift_limit": 0.03,
    "min_signal_dn": 200,
    "map_bin": 8,
}


# ---------------------------------------------------------------- raw frames

@dataclass
class Frame:
    path: Path
    planes: dict  # colour -> 2D uint16, one value per 2x2 Bayer cell
    black: dict
    white: float
    shutter: float
    iso: float
    time: datetime | None

    @property
    def exposure(self):
        return self.shutter * self.iso / 100


def true_shutter(seconds):
    """Cameras label shutter times in round numbers; the real times are thirds
    of a stop (1/60 is 1/64, 30s is 32s). Bulb exposures are left alone."""
    if not seconds or seconds <= 0 or seconds > 31:
        return seconds
    return 2 ** (round(3 * math.log2(seconds)) / 3)


def read_raw(path, colors=("R", "G1", "G2", "B")):
    import rawpy

    path = Path(path)
    with rawpy.imread(str(path)) as raw:
        img = raw.raw_image_visible
        if img.ndim != 2 or raw.raw_pattern is None or raw.raw_pattern.shape != (2, 2):
            raise ValueError(f"{path.name}: not a plain Bayer raw file")
        cell = raw.raw_colors_visible[:2, :2]
        desc = raw.color_desc.decode()
        h, w = (n // 2 * 2 for n in img.shape)
        planes, black = {}, {}
        greens = 0
        for r, c in itertools.product((0, 1), (0, 1)):
            idx = int(cell[r, c])
            name = desc[idx]
            if name == "G":
                greens += 1
                name = f"G{greens}"
            if name in colors:
                planes[name] = img[r:h:2, c:w:2].copy()
                black[name] = float(raw.black_level_per_channel[idx])
        whites = [raw.white_level, *(raw.camera_white_level_per_channel or [])]
        white = float(min(v for v in whites if v and v > 0))
        o = raw.other
    # Some bodies clip below the documented level. A pile-up of pixels at
    # exactly the frame's maximum gives the real clipping point away.
    top = max(int(p.max()) for p in planes.values())
    if 0.7 * white < top < white:
        piled = sum(int((p == top).sum()) for p in planes.values())
        if piled > max(50, 1e-4 * sum(p.size for p in planes.values())):
            white = float(top)
    return Frame(path, planes, black, white, true_shutter(o.shutter_speed),
                 float(o.iso_speed or 0), o.timestamp)


def raw_files(folder):
    folder = Path(folder) if folder else None
    if not folder or not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.suffix.lower() in RAW_SUFFIXES and not p.name.startswith("."))


def read_header(path):
    """Shooting data only, without decoding the image."""
    import rawpy

    with rawpy.imread(str(path)) as raw:
        return raw.other


def shot_order(files):
    """Capture order. File names alone break when the counter wraps past 9999."""
    stamped = []
    for p in files:
        t = read_header(p).timestamp
        stamped.append((t.timestamp() if t else 0, p.name, p))
    return [p for _, _, p in sorted(stamped)]


# ------------------------------------------------------------------ manifest

def expected_order(count, without=()):
    """The shooting order for this many frames, or None if it fits no known set."""
    if not without:
        return SEQUENCES.get(count)
    order = [(b, p) for b, p in FULL if b not in without]
    return {len(order): order, len(order) + 1: order + REPEAT}.get(count)


def load_manifest(folder, without=()):
    """Rows of file, band, pol. SET/frames.csv wins; otherwise the shooting
    order is assumed from the number of frames and written there to check."""
    folder = Path(folder)
    path = folder / "frames.csv"
    if not path.exists():
        files = shot_order(raw_files(folder / "raw"))
        order = expected_order(len(files), without)
        if order is None and without:
            raise SystemExit(f"{len(files)} raw frames in {folder / 'raw'} do not fit a set "
                             f"without {', '.join(without)}. Write {path} by hand")
        if order is None:
            raise SystemExit(
                f"{len(files)} raw frames in {folder / 'raw'}, and the known sets have "
                f"{', '.join(map(str, sorted(SEQUENCES)))}. Write {path} by hand: "
                "header file,band,pol then one line per frame.")
        with path.open("w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["file", "band", "pol"])
            out.writerows([p.name, b, a] for p, (b, a) in zip(files, order))
    rows = []
    with path.open(newline="") as f:
        for n, row in enumerate(csv.DictReader(f), 2):
            band, pol = row["band"].strip(), row["pol"].strip()
            if band not in BANDS:
                raise SystemExit(f"{path}:{n}: unknown band {band!r}, use {', '.join(BANDS)}")
            file = folder / "raw" / row["file"].strip()
            if not file.exists():
                raise SystemExit(f"{path}:{n}: {file} not found")
            rows.append({"file": file, "band": band, "pol": pol,
                         "shutter": float(row.get("shutter") or 0) or None})
    clash = {r["band"] for r in rows} & set(without)
    if clash:
        raise SystemExit(f"{path} already lists {', '.join(sorted(clash))} frames. "
                         "Correct it, or delete it and run again")
    return rows


# --------------------------------------------------------------- calibration

class Calibration:
    """Master darks by exposure and master flats by band."""

    def __init__(self, darks, flats, notes):
        self.notes = notes
        self.dark_files = {}
        for p in raw_files(darks):
            o = read_header(p)
            key = self.key(true_shutter(o.shutter_speed), o.iso_speed)
            self.dark_files.setdefault(key, []).append(p)
        self.flats_dir = Path(flats) if flats else None
        self._darks, self._flats = {}, {}

    @staticmethod
    def key(shutter, iso):
        return (round(shutter, 6), float(iso))

    def dark(self, frame):
        """(dark level, hot-pixel mask) per colour."""
        key = self.key(frame.shutter, frame.iso)
        if key not in self._darks:
            files = self.dark_files.get(key)
            if files:
                frames = [read_raw(p) for p in files]
                out = {}
                for c in frames[0].planes:
                    d = np.median(np.stack([f.planes[c] for f in frames]), axis=0).astype(np.float32)
                    mid = np.median(d)
                    spread = 1.4826 * np.median(np.abs(d - mid))
                    hot = d - mid > max(50.0, 10 * spread)
                    out[c] = (d, hot)
                self._darks[key] = out
            else:
                self.note(f"no dark for {fmt_shutter(key[0])} ISO {key[1]:g}: "
                          "used the black level stored in the file")
                self._darks[key] = None
        if self._darks[key] is None:
            return {c: (np.float32(b), None) for c, b in frame.black.items()}
        return self._darks[key]

    def signal(self, frame, band):
        """Dark-subtracted counts, flat-corrected, averaged over the band's
        photosites. NaN where clipped, hot or outside the filter."""
        dark = self.dark(frame)
        total, clipped = 0, False
        for c in CHANNELS[band]:
            level, hot = dark[c]
            raw = frame.planes[c]
            x = raw.astype(np.float32) - level
            clipped = clipped | (raw >= 0.98 * frame.white)
            if hot is not None:
                x[hot] = np.nan
            total = total + x
        x = total / len(CHANNELS[band])
        flat = self.flat(band)
        if flat is not None:
            if flat.shape != x.shape:
                raise SystemExit(f"flat for {band} has a different frame size")
            x = x / flat
        x[clipped] = np.nan
        return x, clipped

    def flat(self, band):
        if band not in self._flats:
            files = raw_files(self.flats_dir / band) if self.flats_dir else []
            self._flats[band] = None
            if files:
                stack = []
                for p in files:
                    f = read_raw(p)
                    dark, x = self.dark(f), 0
                    for c in CHANNELS[band]:
                        if np.mean(f.planes[c] >= 0.98 * f.white) > 1e-3:
                            raise SystemExit(f"flat {p} is clipped, reshoot it darker")
                        x = x + f.planes[c].astype(np.float32) - dark[c][0]
                    h, w = x.shape
                    mid = x[int(h * .45):int(h * .55), int(w * .45):int(w * .55)]
                    stack.append(x / np.median(mid))
                flat = np.median(np.stack(stack), axis=0)
                flat[flat < 0.2] = np.nan  # outside the 25mm filter
                self._flats[band] = flat
            else:
                self.note(f"no flat for {band}: corner darkening is not corrected")
        return self._flats[band]

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)


def fmt_shutter(s):
    return f"{s:.3g}s" if s >= 0.3 else f"1/{1 / s:.0f}s"


# --------------------------------------------------------------- polarimetry

def stokes_matrix(angles_deg, efficiency):
    """Least-squares inverse of I = (S0 + e S1 cos 2a + e S2 sin 2a) / 2."""
    a = np.radians(np.asarray(angles_deg, float))
    m = 0.5 * np.stack([np.ones_like(a), efficiency * np.cos(2 * a),
                        efficiency * np.sin(2 * a)], axis=1)
    if np.linalg.cond(m) > 1e3:
        return None
    return np.linalg.pinv(m)


def dolp_aolp(s0, s1, s2):
    return np.hypot(s1, s2) / s0, np.degrees(0.5 * np.arctan2(s2, s1)) % 180


def measure_polarization(values, sems, angles, efficiency, drift):
    """Stokes values from mean brightness at each polarizer angle, with two
    separate errors: photon noise, and the scene changing between frames."""
    inv = stokes_matrix(angles, efficiency)
    v = np.asarray(values, float)
    s = inv @ v
    q = s[1:] / s[0]
    dolp, aolp = dolp_aolp(*s)
    jac = (inv[1:] - np.outer(q, inv[0])) / s[0]
    noise = math.sqrt(np.sum((jac * np.asarray(sems)) ** 2) / 2)
    out = {"s0": s[0], "s1": s[1], "s2": s[2], "dolp": dolp, "aolp_deg": aolp,
           "dolp_noise": noise, "dolp_drift_bound": None, "detected": None,
           "aolp_error_deg": None}
    # Noise can only push DoLP up from zero, so take it back out.
    out["dolp_debiased"] = math.sqrt(max(dolp ** 2 - noise ** 2, 0))
    if drift is not None:
        # Worst case: every later frame is off by the drift of the whole set.
        shift = 0.0
        for signs in itertools.product((-1, 1), repeat=len(v) - 1):
            t = inv @ (v * (1 + abs(drift) * np.array((0, *signs))))
            shift = max(shift, float(np.hypot(*(t[1:] / t[0] - q))))
        error = 3 * noise + shift
        out["dolp_drift_bound"] = shift
        out["detected"] = bool(dolp > error)
        out["aolp_error_deg"] = math.degrees(0.5 * math.asin(min(1, error / dolp))) if dolp else 45.0
    return out


# ----------------------------------------------------------------- measuring

def roi_slice(roi):
    x, y, w, h = (int(v) // 2 for v in roi)
    return np.s_[y:y + h, x:x + w]


def box_mean(img):
    """Mean and its noise. Noise comes from differences between neighbours, so
    smooth gradients in the scene do not count as noise."""
    good = np.isfinite(img)
    n = int(good.sum())
    if n < 100:
        return math.nan, math.nan
    d = np.diff(img, axis=1)
    d = d[np.isfinite(d)]
    sigma = 1.4826 * np.median(np.abs(d - np.median(d))) / math.sqrt(2)
    return float(np.mean(img[good], dtype=np.float64)), float(sigma / math.sqrt(n))


def scene_drift(first, last):
    """Largest fractional change over the box and its four quarters, so motion
    that cancels in the overall mean still shows."""
    h, w = first.shape
    parts = [np.s_[:, :]] + [np.s_[r, c] for r in (np.s_[:h // 2], np.s_[h // 2:])
                             for c in (np.s_[:w // 2], np.s_[w // 2:])]
    changes = []
    for p in parts:
        good = np.isfinite(first[p]) & np.isfinite(last[p])
        if good.sum() < 100:
            continue
        changes.append(float(last[p][good].mean(dtype=np.float64)
                             / first[p][good].mean(dtype=np.float64) - 1))
    return max(changes, key=abs) if changes else None


def image_shift(a, b, size=1024):
    """Shift of b against a in sensor pixels (dx, dy), or None if the scene has
    too little structure to tell, as in plain fog."""
    h, w = (min(n, size) // 2 * 2 for n in a.shape)
    y, x = (a.shape[0] - h) // 2, (a.shape[1] - w) // 2
    win = np.outer(np.hanning(h), np.hanning(w))
    ft = []
    for img in (a, b):
        crop = img[y:y + h, x:x + w].astype(np.float64)
        mid = np.nanmedian(crop)
        crop = np.where(np.isfinite(crop), crop, mid) - mid
        ft.append(np.fft.rfft2(crop * win))
    cross = np.conj(ft[0]) * ft[1]
    cross /= np.abs(cross) + 1e-12
    fy, fx = np.fft.fftfreq(h)[:, None], np.fft.rfftfreq(w)[None]
    corr = np.fft.irfft2(cross * np.exp(-(fx ** 2 + fy ** 2) / (2 * 0.1 ** 2)), s=(h, w))
    py, px = np.unravel_index(np.argmax(corr), corr.shape)
    if corr[py, px] < 12 * corr.std():
        return None

    def refine(m, c, p):
        d = m - 2 * c + p
        return 0.0 if d == 0 else 0.5 * (m - p) / d

    c = corr[py, px]
    dy = py + refine(corr[py - 1, px], c, corr[(py + 1) % h, px])
    dx = px + refine(corr[py, px - 1], c, corr[py, (px + 1) % w])
    return (2 * float((dx + w / 2) % w - w / 2), 2 * float((dy + h / 2) % h - h / 2))


def move(img, dx, dy):
    """Undo a shift given in sensor pixels, to the nearest Bayer cell."""
    sx, sy = round(dx / 2), round(dy / 2)
    out = np.full_like(img, np.nan)
    h, w = img.shape
    if abs(sx) >= w or abs(sy) >= h:
        return out
    out[max(0, -sy):h - max(0, sy), max(0, -sx):w - max(0, sx)] = \
        img[max(0, sy):h - max(0, -sy), max(0, sx):w - max(0, -sx)]
    return out


def binned(img, n):
    h, w = (s // n * n for s in img.shape)
    x = img[:h, :w].reshape(h // n, n, w // n, n)
    good = np.isfinite(x).sum(axis=(1, 3))
    total = np.nansum(x, axis=(1, 3), dtype=np.float64)
    return np.where(good >= n * n / 2, total / np.maximum(good, 1), np.nan)


def check_filter(frame, dark, band):
    """Does the colour balance match the filter this frame is labelled with?"""
    level = {}
    for name, planes in (("R", ("R",)), ("G", ("G1", "G2")), ("B", ("B",))):
        level[name] = np.mean([np.median(frame.planes[c] - dark[c][0]) for c in planes])
    if min(level.values()) < -20 or max(level.values()) < 50:
        return None  # too dark to say
    best = max(level, key=level.get)
    want = {"450": "B", "550": "G", "650": "R"}.get(band)
    if want and best != want:
        return f"labelled {band} but {best} is the brightest channel, expected {want}"
    if band == "850" and max(level.values()) > 3 * max(min(level.values()), 1):
        return "labelled 850 but the colour channels are far apart, expected near equal"
    return None


def load_config(folder, path=None):
    cfg = json.loads(json.dumps(DEFAULTS))
    path = Path(path) if path else Path(folder) / "config.json"
    if path.exists():
        user = json.loads(path.read_text())
        unknown = set(user) - set(DEFAULTS)
        if unknown:
            raise SystemExit(f"{path}: unknown settings {', '.join(sorted(unknown))}")
        for k, v in user.items():
            cfg[k] = {**cfg[k], **v} if isinstance(cfg[k], dict) else v
    return cfg


def analyze(folder, darks=None, flats=None, config=None, rois=None, align=False, maps=True,
            without=()):
    folder = Path(folder)
    cfg = load_config(folder, config)
    if rois:
        cfg["rois"] = rois
    rows = load_manifest(folder, without)
    notes = []
    cal = Calibration(darks or folder / "darks", flats or folder / "flats", notes)

    by_band, repeats = {}, {}
    for row in rows:
        band = by_band.setdefault(row["band"], {})
        if row["pol"] in band:
            repeats[(row["band"], row["pol"])] = row
        else:
            if row["pol"] != "none" and row["pol"] not in cfg["pol_angles"]:
                raise SystemExit(f"{row['file'].name}: unknown polarizer position {row['pol']!r}")
            band[row["pol"]] = row

    out = folder / "analysis"
    out.mkdir(exist_ok=True)
    result = {"set": folder.name, "frames": len(rows), "drift": {}, "bands": {}, "notes": notes}

    def load(row):
        f = read_raw(row["file"])
        if row["shutter"]:
            f.shutter = row["shutter"]
        if not f.shutter or not f.iso:
            raise SystemExit(f"{f.path.name}: no shutter or ISO in the file")
        x, clipped = cal.signal(f, row["band"])
        problem = check_filter(f, cal.dark(f), row["band"])
        if problem:
            cal.note(f"{f.path.name}: {problem}. Check frames.csv")
        return f, x / f.exposure, clipped

    # Drift first: every polarization error below depends on it.
    boxes, drift, cache = None, {}, {}
    for (band, pol), row in repeats.items():
        f0, first, _ = cache[(band, pol)] = load(by_band[band][pol])
        f1, last, _ = load(row)
        boxes = boxes or default_boxes(cfg, first.shape)
        if (f0.shutter, f0.iso) != (f1.shutter, f1.iso):
            cal.note(f"{band} {pol} and its repeat have different exposures")
        for name, roi in boxes.items():
            d = scene_drift(first[roi_slice(roi)], last[roi_slice(roi)])
            drift[name] = max((v for v in (d, drift.get(name)) if v is not None),
                              key=abs, default=None)
        moved = image_shift(first, last)
        result["drift"]["camera_shift_px"] = moved
        if moved and math.hypot(*moved) > 2:
            cal.note(f"the camera moved {math.hypot(*moved):.1f} px between the first and last frame")
    if not repeats:
        cal.note("no repeat frame: drift unknown, so no polarization is called detected")
    result["drift"]["fraction"] = drift
    for name, d in drift.items():
        if d is not None and abs(d) > cfg["drift_limit"]:
            cal.note(f"{name}: brightness drifted {d:+.1%} during the set, over the "
                     f"{cfg['drift_limit']:.0%} limit. Treat the set as suspect")

    for band in [b for b in BANDS if b in by_band]:
        info = {"frames": {}, "rois": {}}
        images, clips = {}, {}
        for pol, row in by_band[band].items():
            f, x, clipped = cache.pop((band, pol), None) or load(row)
            images[pol], clips[pol] = x, clipped
            info["frames"][pol] = {"file": f.path.name, "shutter": f.shutter, "iso": f.iso,
                                   "time": f.time.isoformat() if f.time else None}
        boxes = boxes or default_boxes(cfg, x.shape)
        if len({(v["shutter"], v["iso"]) for v in info["frames"].values()}) > 1:
            cal.note(f"{band}: exposure changed between polarizer frames")

        pols = [p for p in images if p != "none"]
        for p in pols[1:]:
            shift = image_shift(images[pols[0]], images[p])
            info["frames"][p]["shift_px"] = shift
            if shift and math.hypot(*shift) > 2:
                if align:
                    images[p] = move(images[p], *shift)
                    clips[p] = np.nan_to_num(move(clips[p].astype(np.float32), *shift)) > 0
                cal.note(f"{band} {p}: moved {math.hypot(*shift):.1f} px against {pols[0]}, "
                         + ("aligned" if align else "rerun with --align"))

        eff = cfg["polarizer_efficiency"].get(band, 1.0)
        angles = [cfg["pol_angles"][p] for p in pols]
        inv = stokes_matrix(angles, eff) if eff and len(pols) >= 3 else None
        if eff is None:
            info["polarization"] = "polarizer does not work in this band"
        elif inv is not None:
            info["polarization"] = "measured" if band in cfg["polarizer_efficiency"] else "efficiency unverified"
        else:
            info["polarization"] = "not enough polarizer positions"
        if inv is not None and band == "850" and band not in cfg["polarizer_efficiency"]:
            cal.note("850: a near-zero polarization may only mean the polarizer fails in "
                     "infrared. Run the glare test before reading it")

        # A pixel lost in one frame is dropped from all, or the means disagree.
        lost = np.any([~np.isfinite(x) for x in images.values()], axis=0)
        clip = np.any(list(clips.values()), axis=0)
        for x in images.values():
            x[lost] = np.nan
        for name, roi in boxes.items():
            s = roi_slice(roi)
            info["rois"][name] = measure_box(
                {p: x[s] for p, x in images.items()}, float(clip[s].mean()), angles, pols,
                eff, inv, drift.get(name))
            r = info["rois"][name]
            dn = r.pop("mean_rate", math.nan) * f.exposure
            r["signal_dn"] = dn
            if r["clipped"] > 0.01:
                cal.note(f"{band} {name}: {r['clipped']:.0%} clipped, not usable. Shorten the exposure")
            elif not dn >= cfg["min_signal_dn"]:
                cal.note(f"{band} {name}: only {dn:.0f} counts of signal. Lengthen the exposure")
            if (r.get("dolp") or 0) > 1:
                cal.note(f"{band} {name}: DoLP over 100% is impossible. Check frames.csv and drift")
        if maps:
            save_maps(out, band, images, pols, inv, cfg["map_bin"], boxes)
        result["bands"][band] = info

    result["rois"] = {n: list(map(int, r)) for n, r in boxes.items()}
    result["spectrum"] = {n: spectrum(result["bands"], n, cfg["response"]) for n in boxes}
    if {"target", "sky"} <= set(boxes):
        # Contrast of the landmark against the sky behind it, per band.
        result["contrast"] = {
            b: v["rois"]["target"]["s0"] / v["rois"]["sky"]["s0"] - 1
            for b, v in result["bands"].items()
            if v["rois"]["target"].get("s0") and v["rois"]["sky"].get("s0")}
    write_results(out, result)
    return result


def default_boxes(cfg, shape):
    h, w = (2 * n for n in shape)
    boxes = cfg["rois"] or {"center": [w * 3 // 8, h * 3 // 8, w // 4, h // 4]}
    for name, (x, y, bw, bh) in boxes.items():
        if x < 0 or y < 0 or bw < 40 or bh < 40 or x + bw > w or y + bh > h:
            raise SystemExit(f"box {name} does not fit the {w}x{h} frame, or is under 40 px")
    return boxes


def measure_box(images, clipped, angles, pols, eff, inv, drift):
    means = {p: box_mean(x) for p, x in images.items()}
    r = {"clipped": clipped, "mean_rate": max((m for m, _ in means.values()), default=math.nan)}
    if clipped > 0.01 or not all(m > 0 for m, _ in means.values()):
        return r
    vals, sems = [means[p][0] for p in pols], [means[p][1] for p in pols]
    if inv is not None:
        r.update(measure_polarization(vals, sems, angles, eff, drift))
    elif pols:
        # Without a full solution, H + V is still the true brightness. Anything
        # less is twice the mean, right only if the light is unpolarized.
        a = {x % 180: v for x, v in zip(angles, vals)}
        pair = next(((x, x + 90) for x in a if x + 90 in a), None)
        if eff and pair:
            r["s0"] = a[pair[0]] + a[pair[1]]
            r["hv_difference"] = (a[pair[0]] - a[pair[1]]) / r["s0"] / eff
        else:
            r["s0"] = 2 * float(np.mean(vals))
            r["s0_assumes_unpolarized"] = bool(eff)
    else:
        r["s0"] = means["none"][0]
        r["s0_without_polarizer"] = True
    if "none" in means and pols and "s0" in r:
        r["polarizer_transmission"] = r["s0"] / 2 / means["none"][0]
    return r


def spectrum(bands, roi, response):
    s0 = {b: bands[b]["rois"][roi]["s0"] for b in bands
          if b != "open" and "s0" in bands[b]["rois"][roi]}
    out = {}
    if "550" in s0:
        out["ratio_to_550"] = {b: v / s0["550"] for b, v in s0.items()}
    done = {b: v / response[b] for b, v in s0.items() if response.get(b)}
    if len(done) >= 2:
        # Brightness ~ wavelength^-n: about 4 for clean air, near 0 for fog.
        slope = np.polyfit(np.log([float(b) for b in done]), np.log(list(done.values())), 1)[0]
        out["exponent"] = -float(slope)
        out["exponent_bands"] = list(done)
    return out


# ------------------------------------------------------------------- outputs

def save_maps(out, band, images, pols, inv, n, boxes):
    small = {p: binned(x, n) for p, x in images.items()}
    if inv is None:
        s0 = np.mean([small[p] for p in pols], axis=0) * 2 if pols else small["none"]
        arrays = {"s0": s0}
    else:
        s = np.tensordot(inv, np.stack([small[p] for p in pols]), axes=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            dolp, aolp = dolp_aolp(*s)
        arrays = {"s0": s[0], "s1": s[1], "s2": s[2], "dolp": dolp, "aolp_deg": aolp}
    np.savez_compressed(out / f"map_{band}.npz", **{k: v.astype(np.float32) for k, v in arrays.items()})
    draw_maps(out / f"map_{band}.png", band, arrays, boxes, 2 * n)


def draw_maps(path, band, arrays, boxes, step):
    from PIL import Image, ImageDraw

    def gray(x, top):
        return np.repeat((np.clip(np.nan_to_num(x / top), 0, 1) * 255).astype(np.uint8)[..., None], 3, 2)

    def high(x):
        good = x[np.isfinite(x)]
        return max(float(np.percentile(good, 99.5)), 1e-9) if good.size else 1.0

    top = high(arrays["s0"])
    panels = [(f"{band}  brightness", gray(np.sqrt(np.clip(arrays["s0"], 0, None)), math.sqrt(top)))]
    if "dolp" in arrays:
        top = min(high(arrays["dolp"]), 1.0)
        panels.append((f"polarization, white = {top:.0%}", gray(arrays["dolp"], top)))
        hsv = np.stack([np.nan_to_num(arrays["aolp_deg"]) / 180 * 255,
                        np.full(arrays["dolp"].shape, 255.0),
                        np.clip(np.nan_to_num(arrays["dolp"] / top), 0, 1) * 255], 2).astype(np.uint8)
        panels.append(("angle: red 0, green 60, blue 120", np.asarray(Image.fromarray(hsv, "HSV").convert("RGB"))))
    h, w = arrays["s0"].shape
    sheet = Image.new("RGB", (len(panels) * (w + 8) - 8, h + 16))
    draw = ImageDraw.Draw(sheet)
    for i, (title, px) in enumerate(panels):
        x0 = i * (w + 8)
        sheet.paste(Image.fromarray(px), (x0, 16))
        draw.text((x0 + 2, 2), title, fill="white")
        for name, (x, y, bw, bh) in boxes.items():
            a, b = x0 + x // step, 16 + y // step
            draw.rectangle((a, b, a + bw // step, b + bh // step), outline="yellow")
            draw.text((a + 2, b + 1), name, fill="yellow")
    sheet.save(path)


def clean(x):
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return float(x) if math.isfinite(x) else None
    return x


COLUMNS = ["s0", "s1", "s2", "dolp", "dolp_debiased", "dolp_noise", "dolp_drift_bound", "detected",
           "aolp_deg", "aolp_error_deg", "hv_difference", "signal_dn", "clipped"]


def write_results(out, result):
    (out / "results.json").write_text(json.dumps(clean(result), indent=2) + "\n")
    with (out / "results.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["set", "band", "roi", "polarization", *COLUMNS])
        for band, info in result["bands"].items():
            for roi, r in info["rois"].items():
                w.writerow([result["set"], band, roi, info["polarization"],
                            *("" if r.get(c) is None else r[c] for c in COLUMNS)])
    (out / "summary.txt").write_text(summary(result) + "\n")


def summary(result):
    lines = [f"Set {result['set']}, {result['frames']} frames"]
    for name in result["rois"]:
        d = result["drift"]["fraction"].get(name)
        lines += ["", f"Box {name}: drift " + (f"{d:+.1%}" if d is not None else "unknown"),
                  f"  {'band':<5} {'S0 per s':>10} {'DoLP':>7} {'noise':>7} {'drifterr':>8} {'angle':>12}  verdict"]
        for band, info in result["bands"].items():
            r = info["rois"][name]
            if "s0" not in r:
                lines.append(f"  {band:<5} not usable")
                continue
            line = f"  {band:<5} {r['s0']:>10.4g}"
            if "dolp" in r:
                bound, seen = r["dolp_drift_bound"], r["detected"]
                angle = f"{r['aolp_deg']:.0f} +/- {r['aolp_error_deg']:.0f}" if seen else "-"
                line += (f" {r['dolp_debiased']:>7.1%} {r['dolp_noise']:>7.2%} "
                         f"{f'{bound:.1%}' if bound is not None else '?':>8} {angle:>12}  "
                         + {True: "polarized", False: "not above error", None: "drift unknown"}[seen])
            elif "hv_difference" in r:
                line += f"  (H-V)/(H+V) {r['hv_difference']:+.1%}, no angle"
            else:
                line += f"  brightness only: {info['polarization']}"
            lines.append(line)
        spec = result["spectrum"][name]
        if "ratio_to_550" in spec:
            lines.append("  ratio to 550: " + ", ".join(f"{b} {v:.3g}" for b, v in spec["ratio_to_550"].items())
                         + ("" if "exponent" in spec else " (camera response included)"))
        if "exponent" in spec:
            lines.append(f"  spectral exponent {spec['exponent']:.2f} from {', '.join(spec['exponent_bands'])}")
    if "contrast" in result:
        lines += ["", "Target against sky: " + ", ".join(f"{b} {v:+.1%}" for b, v in result["contrast"].items())]
    if result["notes"]:
        lines += ["", "Check:"] + [f"  - {n}" for n in result["notes"]]
    return "\n".join(lines)


def glare(h_file, v_file, band, roi, darks=None):
    """Polarizer efficiency from a reflection shot at H and V. Positive when H
    is brighter, as it must be for glare off a level surface."""
    notes = []
    cal = Calibration(darks, None, notes)
    cal._flats[band] = None  # one spot at one place: no flat needed
    means = []
    for p in (h_file, v_file):
        f = read_raw(p)
        x, clipped = cal.signal(f, band)
        s = roi_slice(roi)
        if clipped[s].mean() > 0.01:
            raise SystemExit(f"{Path(p).name}: the glare is clipped, shorten the exposure")
        means.append(box_mean(x[s])[0] / f.exposure)
    return (means[0] - means[1]) / sum(means), notes


# ----------------------------------------------------------------------- cli

def parse_box(text):
    try:
        box = [int(v) for v in text.split(",")]
        assert len(box) == 4
    except (ValueError, AssertionError):
        raise argparse.ArgumentTypeError("use x,y,w,h in sensor pixels")
    return box


def named_box(text):
    name, eq, box = text.partition("=")
    if not eq:
        raise argparse.ArgumentTypeError("use name=x,y,w,h")
    return name, parse_box(box)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="camera.fogset")
    sub = ap.add_subparsers(dest="cmd", required=True)
    missing = {"action": "append", "default": [], "choices": [b for b in BANDS if b != "450"],
               "help": "a filter that was not shot, can be repeated"}
    p = sub.add_parser("frames", help="list which file is which frame")
    p.add_argument("set")
    p.add_argument("--without", **missing)
    p = sub.add_parser("analyze", help="measure one set")
    p.add_argument("set")
    p.add_argument("--darks", help="folder of dark frames, default SET/darks")
    p.add_argument("--flats", help="folder of flats, one subfolder per band, default SET/flats")
    p.add_argument("--config", help="default SET/config.json")
    p.add_argument("--roi", action="append", type=named_box, metavar="NAME=x,y,w,h")
    p.add_argument("--without", **missing)
    p.add_argument("--align", action="store_true", help="undo camera movement within a band")
    p.add_argument("--no-maps", action="store_true")
    p = sub.add_parser("glare", help="polarizer efficiency from a reflection")
    p.add_argument("h")
    p.add_argument("v")
    p.add_argument("--band", required=True, choices=BANDS)
    p.add_argument("--roi", required=True, type=parse_box, metavar="x,y,w,h")
    p.add_argument("--darks")
    a = ap.parse_args(argv)
    if a.cmd == "frames":
        for row in load_manifest(a.set, a.without):
            print(f"{row['file'].name:<20} {row['band']:<5} {row['pol']}")
    elif a.cmd == "analyze":
        print(summary(analyze(a.set, a.darks, a.flats, a.config, dict(a.roi or []),
                              a.align, not a.no_maps, a.without)))
    else:
        e, notes = glare(a.h, a.v, a.band, a.roi, a.darks)
        print(f"{a.band}: at least {abs(e):.1%} efficient, brighter at {'H' if e > 0 else 'V'}. "
              + ("Works here." if abs(e) > 0.9 else "Weak or badly angled glare: retry near 55 degrees, "
                 f'and if it stays low set "polarizer_efficiency": {{"{a.band}": null}}.'))
        if e < -0.1:
            print("Glare off a level surface is brightest at H. Either H and V are swapped on "
                  "the polarizer, or the reflection came from an upright surface.")
        print("\n".join(notes))


if __name__ == "__main__":
    sys.exit(main())
