"""Synthetic sets with known answers for camera/fogset.py.

The scene is simulated from Malus's law on a polarized plus an unpolarized
beam, not from the Stokes formulas the analysis uses, then written as Bayer
raw files and read back through the same reader as the camera's own files.
Nothing here says anything about a real 6D file.
"""
import csv
import json
import math
import struct
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("rawpy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera import fogset  # noqa: E402

H, W = 480, 640
BLACK, WHITE, GAIN = 2048, 15000, 5.0  # DN, DN, electrons per DN
T0 = datetime(2027, 1, 10, 7, 0, 0)

# How strongly each Bayer colour sees each band.
DYES = {"450": (.05, .15, 1.), "550": (.1, 1., .1), "650": (1., .15, .03),
        "850": (1., .95, .9), "open": (.8, 1., .7)}
SHUTTER = {"450": 1 / 8, "550": 1 / 16, "650": 1 / 16, "850": 1 / 4, "open": 1 / 512}
LABEL = {1 / 16: 1 / 15, 1 / 512: 1 / 500}  # what the camera writes in the file
# Brightness of the scene in DN per second, before the polarizer.
RATE = {"450": 64000, "550": 90000, "650": 70000, "850": 24000, "open": 3.5e6}
TRUTH = {"450": (.30, 100), "550": (.20, 95), "650": (.12, 90), "850": (.08, 85), "open": (.15, 92)}


def write_dng(path, img, shutter, iso=100, when=T0):
    """Smallest uncompressed Bayer (RGGB) DNG that LibRaw reads."""
    h, w = img.shape
    S, L, R, A, B = 3, 4, 5, 2, 1
    rat = lambda x: struct.pack("<II", *((1, round(1 / x)) if x < 1 else (round(x * 1000), 1000)))
    tags = [
        (254, L, 1, struct.pack("<I", 0)), (256, L, 1, struct.pack("<I", w)), (257, L, 1, struct.pack("<I", h)),
        (258, S, 1, struct.pack("<H", 16)), (259, S, 1, struct.pack("<H", 1)), (262, S, 1, struct.pack("<H", 32803)),
        (271, A, 5, b"Test\0"), (272, A, 6, b"Synth\0"), (273, L, 1, None), (277, S, 1, struct.pack("<H", 1)),
        (278, L, 1, struct.pack("<I", h)), (279, L, 1, struct.pack("<I", w * h * 2)),
        (306, A, 20, when.strftime("%Y:%m:%d %H:%M:%S").encode() + b"\0"),
        (33421, S, 2, struct.pack("<HH", 2, 2)), (33422, B, 4, bytes([0, 1, 1, 2])),
        (33434, R, 1, rat(shutter)), (34665, L, 1, None),
        (50706, B, 4, bytes([1, 4, 0, 0])), (50708, A, 6, b"Synth\0"),
        (50714, S, 1, struct.pack("<H", BLACK)), (50717, S, 1, struct.pack("<H", WHITE)),
        (50721, 10, 9, struct.pack("<18i", *sum(([int(i % 4 == 0), 1] for i in range(9)), []))),
        (50778, S, 1, struct.pack("<H", 21)),
    ]
    extra, base, ifd = b"", 8 + 2 + 12 * len(tags) + 4, b""
    data_at = base + sum(len(d) + len(d) % 2 for *_, d in tags if d and len(d) > 4)
    exif = struct.pack("<HHHIHHI", 1, 34855, S, 1, iso, 0, 0)  # LibRaw reads ISO only here
    for tag, typ, n, d in tags:
        d = struct.pack("<I", data_at + (len(exif) if tag == 273 else 0)) if d is None else d
        if len(d) > 4:
            at, extra = base + len(extra), extra + d + b"\0" * (len(d) % 2)
            d = struct.pack("<I", at)
        ifd += struct.pack("<HHI", tag, typ, n) + d.ljust(4, b"\0")
    path.write_bytes(b"II*\0" + struct.pack("<IH", 8, len(tags)) + ifd + b"\0" * 4 + extra + exif
                     + img.astype("<u2").tobytes())


class Camera:
    def __init__(self, seed=1, efficiency=None, vignette=True):
        self.rng = np.random.default_rng(seed)
        y, x = np.mgrid[:H, :W]
        r2 = ((x - W / 2) ** 2 + (y - H / 2) ** 2) / (W / 2) ** 2
        self.vig = 1 - .45 * r2 if vignette else np.ones((H, W))
        self.colour = np.where(y % 2 == 0, np.where(x % 2 == 0, 0, 1), np.where(x % 2 == 0, 1, 2))
        self.hot = self.rng.random((H, W)) < 2e-4
        self.eff = efficiency or {}

    def expose(self, path, band, angle, light, dolp, aolp, shutter, when=T0, iso=100):
        """angle None means no polarizer, light None means lens cap on."""
        dn = np.zeros((H, W))
        if light is not None:
            if angle is not None:
                e = self.eff.get(band, 1.0)  # leaks (1-e)/2 of the crossed state
                c2 = np.cos(np.radians(angle - aolp)) ** 2
                light = light * ((1 - dolp) / 2 + dolp * (e * c2 + (1 - e) / 2))
            dn = light * shutter * self.vig * np.take(DYES[band], self.colour)
        dn = dn + 40 * shutter + self.hot * 4000
        dn = self.rng.poisson(dn * GAIN) / GAIN + self.rng.normal(0, 5, dn.shape)
        # Fixed offset pattern, which only a dark frame removes.
        dn = np.round(dn + BLACK + 6 * np.sin(np.arange(W) / 3))
        write_dng(path, np.clip(dn, 0, WHITE), LABEL.get(shutter, shutter), iso, when)


def scene(band):
    """Smooth fog bank, brighter to the left."""
    return RATE[band] * (1.05 - .1 * np.arange(W) / W) * np.ones((H, 1))


def make_set(tmp, n=16, truth=TRUTH, drift=0.0, cam=None, darks=True, flats=True,
             sequence=None, scenes=scene, rates=None, shift=None):
    cam = cam or Camera()
    raw = tmp / "raw"
    raw.mkdir(parents=True)
    seq = sequence or fogset.SEQUENCES[n]
    for i, (band, pol) in enumerate(seq):
        p, a = truth[band]
        light = scenes(band) * (rates or {}).get(band, 1) * (1 + drift * i / (len(seq) - 1))
        if shift and i in shift:
            light = np.roll(light, shift[i], axis=(1, 0))
        angle = None if pol == "none" else {"H": 0, "V": 90, "D": 45}[pol]
        cam.expose(raw / f"IMG_{(9990 + i) % 10000:04d}.dng", band, angle, light, p, a,
                   SHUTTER[band], T0 + timedelta(seconds=5 * i))
    if darks:
        (tmp / "darks").mkdir()
        for j, t in enumerate(sorted(set(SHUTTER.values()))):
            for k in range(3):
                cam.expose(tmp / "darks" / f"D{j}{k}.dng", "450", None, None, 0, 0, t)
    if flats:
        for band in {b for b, _ in seq}:
            d = tmp / "flats" / band
            d.mkdir(parents=True)
            for k in range(4):
                cam.expose(d / f"F{k}.dng", band, None, np.full((H, W), .6 * WHITE / SHUTTER[band]),
                           0, 0, SHUTTER[band])
    return tmp


def box(res, band, name="center"):
    return res["bands"][band]["rois"][name]


def angle_gap(a, b):
    return abs((a - b + 90) % 180 - 90)


def test_full_set_recovers_known_polarization(tmp_path):
    res = fogset.analyze(make_set(tmp_path / "s"))
    for band, (dolp, aolp) in TRUTH.items():
        r = box(res, band)
        assert abs(r["dolp"] - dolp) < .004, (band, r)
        assert angle_gap(r["aolp_deg"], aolp) < 1, (band, r)
        assert r["detected"]
        want = RATE[band] * np.mean([np.take(DYES[band], {"R": 0, "G1": 1, "G2": 1, "B": 2}[c])
                                     for c in fogset.CHANNELS[band]])
        assert abs(r["s0"] / want - 1) < .02, (band, r["s0"], want)
    assert abs(res["drift"]["fraction"]["center"]) < .005
    assert not res["notes"] or all("850" in n for n in res["notes"]), res["notes"]
    out = tmp_path / "s" / "analysis"
    for f in ("results.json", "results.csv", "summary.txt", "map_450.png", "map_450.npz"):
        assert (out / f).stat().st_size > 0
    json.loads((out / "results.json").read_text())
    assert len(list(csv.DictReader((out / "results.csv").open()))) == 5


@pytest.mark.parametrize("aolp", [0, 30, 45, 90, 135, 170])
def test_every_angle(tmp_path, aolp):
    seq = [("450", "H"), ("450", "V"), ("450", "D"), ("450", "H")]
    s = make_set(tmp_path / "s", truth={"450": (.25, aolp)}, sequence=seq, darks=True)
    (s / "frames.csv").write_text("file,band,pol\n" + "".join(
        f"IMG_{9990 + i}.dng,{b},{p}\n" for i, (b, p) in enumerate(seq)))
    r = box(fogset.analyze(s, maps=False), "450")
    assert abs(r["dolp"] - .25) < .004 and angle_gap(r["aolp_deg"], aolp) < .7, r


def test_unpolarized_fog_is_not_called_polarized(tmp_path):
    truth = {b: (0, 0) for b in TRUTH}
    res = fogset.analyze(make_set(tmp_path / "s", truth=truth, drift=.02), maps=False)
    for band in TRUTH:
        assert box(res, band)["detected"] is False, (band, box(res, band))


@pytest.mark.parametrize("drift", [-.08, .08])
def test_drift_is_measured_flagged_and_bounds_the_error(tmp_path, drift):
    res = fogset.analyze(make_set(tmp_path / "s", drift=drift), maps=False)
    assert abs(res["drift"]["fraction"]["center"] - drift) < .01
    assert any("drifted" in n for n in res["notes"])
    for band, (dolp, _) in TRUTH.items():
        r = box(res, band)
        assert abs(r["dolp"] - dolp) <= r["dolp_drift_bound"] + 3 * r["dolp_noise"], (band, r)


def test_13_frame_set_has_no_850(tmp_path):
    res = fogset.analyze(make_set(tmp_path / "s", n=13), maps=False)
    assert "850" not in res["bands"] and len(res["bands"]) == 4
    assert abs(box(res, "450")["dolp"] - .30) < .004
    assert "center" in res["drift"]["fraction"]


def test_14_frame_set_reads_850_as_brightness_only(tmp_path):
    truth = {**TRUTH, "850": (0, 0)}
    res = fogset.analyze(make_set(tmp_path / "s", n=14, truth=truth))
    r = box(res, "850")
    assert "dolp" not in r and r["s0_assumes_unpolarized"]
    assert abs(r["s0"] / (RATE["850"] * .95) - 1) < .02
    assert "850" in res["spectrum"]["center"]["ratio_to_550"]


def test_polarizer_that_fails_at_850(tmp_path):
    s = make_set(tmp_path / "s", cam=Camera(efficiency={"850": 0.0}))
    res = fogset.analyze(s, maps=False)
    assert not box(res, "850")["detected"] and any("glare test" in n for n in res["notes"])
    (s / "config.json").write_text('{"polarizer_efficiency": {"850": null}}')
    res = fogset.analyze(s, maps=False)
    assert "dolp" not in box(res, "850") and "s0" in box(res, "850")


def test_weak_polarizer_is_corrected_by_its_efficiency(tmp_path):
    s = make_set(tmp_path / "s", cam=Camera(efficiency={"450": .8}))
    assert abs(box(fogset.analyze(s, maps=False), "450")["dolp"] - .24) < .004
    (s / "config.json").write_text('{"polarizer_efficiency": {"450": 0.8}}')
    assert abs(box(fogset.analyze(s, maps=False), "450")["dolp"] - .30) < .005


def test_glare(tmp_path):
    cam = Camera(efficiency={"450": .96})
    for name, angle in (("H", 0), ("V", 90)):
        cam.expose(tmp_path / f"{name}.dng", "450", angle, scene("450"), 1.0, 0, 1 / 8)
    e, _ = fogset.glare(tmp_path / "H.dng", tmp_path / "V.dng", "450", [240, 180, 160, 120])
    assert abs(e - .96) < .01
    e, _ = fogset.glare(tmp_path / "V.dng", tmp_path / "H.dng", "450", [240, 180, 160, 120])
    assert abs(e + .96) < .01  # swapped marks change the sign


def test_set_without_550(tmp_path):
    seq = [f for f in fogset.FULL if f[0] != "550"] + fogset.REPEAT
    s = make_set(tmp_path / "s", sequence=seq)
    res = fogset.analyze(s, maps=False, without=["550"])
    assert set(res["bands"]) == {"450", "650", "850", "open"}
    for band in res["bands"]:
        assert abs(box(res, band)["dolp"] - TRUTH[band][0]) < .004, band
    assert not any("Check frames.csv" in n for n in res["notes"])
    (s / "frames.csv").unlink()
    res = fogset.analyze(s, maps=False)  # forgetting the option is caught by colour
    assert any("labelled 550 but R" in n for n in res["notes"])
    with pytest.raises(SystemExit, match="already lists 550"):
        fogset.analyze(s, maps=False, without=["550"])


def test_flats_fix_the_corners(tmp_path):
    s = make_set(tmp_path / "s", scenes=lambda b: np.full((H, W), float(RATE[b])))
    rois = {"middle": [280, 200, 80, 80], "corner": [0, 0, 80, 80]}
    ratio = lambda r: box(r, "550", "corner")["s0"] / box(r, "550", "middle")["s0"]
    assert abs(ratio(fogset.analyze(s, rois=rois, maps=False)) - 1) < .01
    bare = fogset.analyze(s, rois=rois, flats=tmp_path / "none", maps=False)
    assert ratio(bare) < .7 and any("no flat for 550" in n for n in bare["notes"])


def test_missing_darks_fall_back_and_say_so(tmp_path):
    res = fogset.analyze(make_set(tmp_path / "s", darks=False), maps=False)
    assert abs(box(res, "450")["dolp"] - .30) < .01
    assert any("no dark for" in n for n in res["notes"])


def test_clipped_band_is_refused(tmp_path):
    res = fogset.analyze(make_set(tmp_path / "s", rates={"550": 5}), maps=False)
    r = box(res, "550")
    assert "dolp" not in r and "s0" not in r
    assert any("550" in n and "clipped" in n for n in res["notes"])
    assert "dolp" in box(res, "450")


def test_dim_band_is_flagged(tmp_path):
    res = fogset.analyze(make_set(tmp_path / "s", rates={"650": .02}), maps=False)
    assert any("650" in n and "Lengthen" in n for n in res["notes"])


def test_mislabelled_filters_are_caught(tmp_path):
    seq = fogset.FULL[3:] + fogset.FULL[:3] + fogset.REPEAT  # shot open first, 450 last
    res = fogset.analyze(make_set(tmp_path / "s", sequence=seq), maps=False)
    assert any("Check frames.csv" in n for n in res["notes"])


def test_no_repeat_means_nothing_is_called_detected(tmp_path):
    res = fogset.analyze(make_set(tmp_path / "s", n=15), maps=False)
    assert box(res, "450")["detected"] is None
    assert any("no repeat" in n for n in res["notes"])


def test_original_routine_without_45(tmp_path):
    seq = [(b, p) for b in ("450", "550") for p in ("none", "V", "H")] + [("450", "none")]
    s = make_set(tmp_path / "s", truth={b: (.2, 0) for b in TRUTH}, sequence=seq)
    (s / "frames.csv").write_text("file,band,pol\n" + "".join(
        f"IMG_{9990 + i}.dng,{b},{p}\n" for i, (b, p) in enumerate(seq)))
    r = box(fogset.analyze(s, maps=False), "450")
    assert "dolp" not in r and abs(r["hv_difference"] - .2) < .004
    assert abs(r["polarizer_transmission"] - .5) < .01


def test_unknown_frame_count_asks_for_a_manifest(tmp_path):
    s = make_set(tmp_path / "s", sequence=fogset.FULL[:7], darks=False, flats=False)
    with pytest.raises(SystemExit, match="by hand"):
        fogset.analyze(s)


def textured(band):
    rng = np.random.default_rng(3)
    blocks = rng.random((H // 8, W // 8)).repeat(8, 0).repeat(8, 1)
    return RATE[band] * (.6 + .4 * blocks)


def test_camera_shift_is_found_and_undone(tmp_path):
    s = make_set(tmp_path / "s", scenes=textured, shift={1: (8, -4)}, cam=Camera(vignette=False))
    res = fogset.analyze(s, maps=False)
    dx, dy = res["bands"]["450"]["frames"]["V"]["shift_px"]
    assert abs(dx - 8) < 1 and abs(dy + 4) < 1, (dx, dy)
    assert any("--align" in n for n in res["notes"])
    fixed = fogset.analyze(s, align=True)
    assert abs(box(fixed, "450")["dolp"] - .30) < .005
    m = np.load(s / "analysis" / "map_450.npz")["dolp"][4:-4, 4:-4]
    assert np.nanpercentile(np.abs(m - .30), 95) < .03


def test_plain_fog_gives_no_shift(tmp_path):
    res = fogset.analyze(make_set(tmp_path / "s", n=13), maps=False)
    s = res["bands"]["450"]["frames"]["V"]["shift_px"]
    assert s is None or math.hypot(*s) < 2


def test_spectral_exponent_and_contrast(tmp_path):
    rayleigh = {b: (550 / float(b)) ** 4 for b in ("450", "550", "650", "850")}
    s = make_set(tmp_path / "s", rates={b: v * RATE["550"] / RATE[b] * .35 for b, v in rayleigh.items()})
    peak = {"450": 1.0, "550": 1.0, "650": 1.0, "850": .95}
    (s / "config.json").write_text(json.dumps({"response": peak}))
    res = fogset.analyze(s, rois={"sky": [240, 160, 80, 80], "target": [400, 160, 80, 80]}, maps=False)
    assert abs(res["spectrum"]["sky"]["exponent"] - 4) < .05, res["spectrum"]
    assert abs(res["contrast"]["550"] + .025) < .01


def test_true_shutter():
    for label, real in ((1 / 60, 1 / 64), (1 / 125, 1 / 128), (30, 32), (1 / 8, 1 / 8), (15, 16)):
        assert abs(fogset.true_shutter(label) / real - 1) < 1e-9
    assert fogset.true_shutter(90) == 90


def test_counter_wrap_keeps_shooting_order(tmp_path):
    s = make_set(tmp_path / "s", darks=False, flats=False)
    rows = fogset.load_manifest(s)
    assert rows[0]["file"].name == "IMG_9990.dng" and rows[10]["file"].name == "IMG_0000.dng"
