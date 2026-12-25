import json, pathlib, shutil, tempfile
from datetime import datetime, timezone, date
from forecast import data, rule, page

MET = """station,valid,tmpf,dwpf,mslp,alti,vsby,skyc1,skyc2,skyc3,skyc4,skyl1,skyl2,skyl3,skyl4
SFO,2026-12-13 11:56,52.0,50.0,1021.0,30.15,10.00,BKN,M,M,M,1200.00,M,M,M
HAF,2026-12-13 11:55,51.0,51.0,M,30.14,0.50,VV,M,M,M,200.00,M,M,M
SAC,2026-12-13 11:53,45.0,44.0,1019.5,30.10,10.00,CLR,M,M,M,M,M,M,M
HAF,2026-12-13 15:15,51.0,51.0,M,30.14,0.25,VV,M,M,M,100.00,M,M,M
SFO,2026-12-13 15:15,52.0,50.0,1021.0,30.15,10.00,FEW,M,M,M,3000.00,M,M,M
"""
RAOB = "station,validUTC,levelcode,pressure_mb,height_m,tmpc,dwpc,drct,speed_kts\n" + "\n".join(
    f"KOAK,2026-12-13 00:00:00,4,{1000-i},{h},{t},{t-1},0,0" for i,(h,t) in enumerate(
        [(3,12),(100,11),(250,10),(400,9.5),(450,13),(600,15),(900,13),(1500,9)]))

def test_all():
    m = data.parse_metar_csv(MET)
    s = data.parse_raob_csv(RAOB)
    assert data.ceiling_ft(m["HAF"][0]) == 200
    inv = rule.marine_inversion(s[0][1])
    assert inv and 390 <= inv[0] <= 400 and inv[1] >= 5, inv
    issue = datetime(2026,12,13,12,15,tzinfo=timezone.utc)
    f = rule.features(m, s, issue)
    assert f["gradient_sfo_sac_mb"] == 1.5, f
    p = rule.predict(f, "grandview")
    assert p["fog"] and p["points"] == 5, p
    vt = rule.verify_time(date(2026,12,13), "grandview")
    assert vt.hour == 15 and vt.minute == 0
    assert rule.airport_truth(m, vt) is True
    ss = rule.sunset_local(date(2026,12,13), 37.787, -122.491)
    assert (ss.hour, ss.minute // 10) == (16, 5), ss  # SF sunset ~4:52pm mid Dec
    root = pathlib.Path(tempfile.mkdtemp())
    (root/"predictions").mkdir()
    (root/"predictions"/"2026-12-13.json").write_text(json.dumps({"date":"2026-12-13","rule":"v1","inputs":f,
        "predictions":{k:{"question":"q","verify_utc":vt.isoformat(),**rule.predict(f,k)} for k in rule.POSITIONS}}))
    (root/"photos.csv").write_text("date,position,verdict\n2026-12-13,grandview,socked\n")
    page.build_page(root)
    h = (root/"docs"/"index.html").read_text()
    assert "Fog" in h and "1</span> right of 1" in h
    print("ok", f, p)

test_all()


def test_webcam():
    import io
    from PIL import Image, ImageDraw, ImageFilter
    from forecast import webcam
    def frame(fog, light=150):
        im = Image.new("L", (200, 120), light)
        d = ImageDraw.Draw(im)
        for x in (90, 100, 110):
            d.line((x, 10, x, 110), fill=max(0, light - 110), width=2)  # a tower
        if fog:
            im = Image.blend(im.filter(ImageFilter.GaussianBlur(6)), Image.new("L", im.size, 200), fog)
        b = io.BytesIO(); im.save(b, "JPEG"); return b.getvalue()
    cam = {"roi": (0.35, 0.0, 0.65, 0.5), "sky": (0.0, 0.0, 0.2, 0.5), "ref": None}
    t, s = webcam.measure(frame(0), cam["roi"]), webcam.measure(frame(0), cam["sky"])
    cam["ref"] = t["edges"] - s["edges"]
    assert webcam.judge(frame(0), cam)[0] == "clear"
    assert webcam.judge(frame(0.95), cam)[0] == "socked"
    assert webcam.judge(frame(0, light=20), cam)[0] is None
    T, C = "target", "in_cloud"
    assert webcam.combine([{"role": T, "verdict": "clear"}, {"role": C, "verdict": "socked"}]) == "socked"
    assert webcam.combine([{"role": T, "verdict": "clear"}, {"role": C, "verdict": "clear"}]) == "clear"
    assert webcam.combine([{"role": T, "verdict": "clear"}, {"role": T, "verdict": "socked"}]) == "socked"
    assert webcam.combine([{"role": C, "verdict": "partial"}]) is None
    ref = (pathlib.Path(webcam.REFS) / "sutrotower-cam02-clear.jpg").read_bytes()
    s2 = webcam.CAMS["eaglespoint"][0]
    assert webcam.on_preset(ref, s2)
    assert webcam.judge(ref, s2)[0] == "clear"
    nk = webcam.CAMS["grandview"][0]
    assert not webcam.on_preset(ref, nk)  # another camera's bar
    assert not webcam.on_preset(frame(0), s2)  # wrong size
    from datetime import timedelta
    vt = datetime(2026, 12, 13, 15, 0, tzinfo=timezone.utc)
    assert webcam.capture("x", "grandview", vt, vt - timedelta(minutes=30)) is None
    assert webcam.capture("x", "grandview", vt, vt + timedelta(hours=12)) is None


def test_dec15_sea_of_cloud():
    """Dawn Dec 15 2026: Nichol Knob sat inside fog and the fog lay below the
    Sutro camera. Neither says anything about Sutro's top."""
    import pathlib
    from forecast import webcam
    ev = pathlib.Path(__file__).resolve().parent.parent / "evidence"
    nk, s2 = webcam.CAMS["grandview"][:2]
    a = webcam.judge((ev / "2026-12-15-grandview-nicholknob-cam01.jpg").read_bytes(), nk)
    b = webcam.judge((ev / "2026-12-15-grandview-sutrotower-cam02.jpg").read_bytes(), s2)
    assert a[0] is None and "in fog" in a[2], a
    assert b[0] is None and "below the camera" in b[2], b
    assert webcam.combine([{"role": "target", **dict(zip(("verdict",), a))},
                           {"role": "in_cloud", **dict(zip(("verdict",), b))}]) is None


def test_dec15_dusk_is_clear():
    """Sunset Dec 15 2026: the bridge plainly visible in dim light."""
    import pathlib
    from forecast import webcam
    ev = pathlib.Path(__file__).resolve().parent.parent / "evidence"
    v = webcam.judge((ev / "2026-12-15-eaglespoint-sutrotower-cam02.jpg").read_bytes(),
                     webcam.CAMS["eaglespoint"][0])
    assert v[0] == "clear", v
    v = webcam.judge((ev / "2026-12-15-grandview-sutrotower-cam02.jpg").read_bytes(),
                     webcam.CAMS["eaglespoint"][0])
    assert v[0] == "socked", v  # dawn: the Golden Gate under the deck


def test_late_and_in_cloud():
    import pathlib
    from forecast import webcam
    ev = pathlib.Path(__file__).resolve().parent.parent / "evidence"
    s2_gv, s2_ep = webcam.CAMS["grandview"][1], webcam.CAMS["eaglespoint"][0]
    # Dec 17 dawn: Sutro's base camera inside cloud.
    assert webcam.judge((ev / "2026-12-17-grandview-sutrotower-cam02.jpg").read_bytes(), s2_gv)[0] == "socked"
    # Dec 17, 34 min after sunset: street lights are not the bridge.
    assert webcam.judge((ev / "2026-12-17-eaglespoint-sutrotower-cam02.jpg").read_bytes(), s2_ep)[0] is None
    # Dec 19 sunset, overcast: the south tower is plainly there.
    assert webcam.judge((ev / "2026-12-19-eaglespoint-sutrotower-cam02.jpg").read_bytes(), s2_ep)[0] == "clear"
    assert webcam.late_for("eaglespoint") < webcam.late_for("grandview")


def test_unsettled_window_keeps_nearest_frame():
    """Dec 22: Nichol off view all window, Sutro in_cloud clear. The outcome
    must carry the frame nearest 7am, not the last one at window close."""
    from datetime import timedelta
    from forecast import webcam
    tmp = pathlib.Path(tempfile.mkdtemp())
    saved = (webcam.ROOT, webcam.EVID, webcam._get, webcam.aimed, webcam.judge)
    seen = []
    try:
        webcam.ROOT, webcam.EVID = tmp, tmp / "evidence"
        webcam._get = lambda url: f"frame{len(seen)}".encode()
        webcam.aimed = lambda b, cam: cam if cam["role"] == "in_cloud" else None
        webcam.judge = lambda b, cam: (seen.append(b) or "clear", 0.8, "rooftops below visible")
        vt = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
        out = None
        for m in (-4, 1, 20, 51):
            out = webcam.capture("2026-12-22", "grandview", vt, vt + timedelta(minutes=m))
            assert (out is None) == (m < 50)
        assert out["verdict"] is None and out["offset_min"] == 1
        assert not webcam.NEAREST
    finally:
        webcam.ROOT, webcam.EVID, webcam._get, webcam.aimed, webcam.judge = saved
        shutil.rmtree(tmp)


def test_nichol_nudged_aim():
    """Since Dec 15 2026 Nichol Knob rests 0.02 degrees off the first aim."""
    from forecast import webcam
    ev = pathlib.Path(__file__).resolve().parent.parent / "evidence"
    nk, s2 = webcam.CAMS["grandview"][:2]
    def look(day):
        b = (ev / f"2026-12-{day}-grandview-nicholknob-cam01.jpg").read_bytes()
        cam = webcam.aimed(b, nk)
        assert cam, day
        return webcam.judge(b, cam)
    assert look(22)[0] == "clear"          # mast plainly on the horizon
    assert look(17)[0] is None and look(21)[0] is None  # night mode
    ref = (pathlib.Path(webcam.REFS) / "nicholknob-cam01-clear.jpg").read_bytes()
    assert webcam.aimed(ref, nk)["roi"] == nk["roi"]
    assert webcam.judge(ref, webcam.aimed(ref, nk))[0] == "clear"


def test_lights_below_are_not_cloud():
    from forecast import webcam
    ev = pathlib.Path(__file__).resolve().parent.parent / "evidence"
    s2 = webcam.CAMS["grandview"][1]
    v = webcam.judge((ev / "2026-12-21-grandview-sutrotower-cam02.jpg").read_bytes(), s2)
    assert v[0] is None and "lights" in v[2], v
    v = webcam.judge((ev / "2026-12-17-grandview-sutrotower-cam02.jpg").read_bytes(), s2)
    assert v[0] == "socked", v  # blank frame, not one light


def test_rule_v2():
    from datetime import timedelta
    from forecast import rule_v2
    t = datetime(2026, 1, 10, 12, 15, tzinfo=timezone.utc)
    ob = lambda h, ft, dew=50.0: {"t": t - timedelta(hours=h), "dwpf": dew,
                                  "layers": [("OVC", ft)] if ft else []}
    met = {"HAF": [ob(1.2, 900.0), ob(0.2, 900.0)], "OAK": [ob(0.3, None)]}
    assert rule_v2.predict(met, t) == {"grandview": True, "eaglespoint": True}
    met["OAK"] = [ob(0.3, None, dew=40.0)]  # dry air: the evening call drops
    assert rule_v2.predict(met, t) == {"grandview": True, "eaglespoint": False}
    met["HAF"] = [ob(1.2, None), ob(0.2, 900.0)]  # ceiling only just arrived
    met["OAK"] = [ob(0.3, None)]
    assert rule_v2.predict(met, t) == {"grandview": True, "eaglespoint": False}
    met = {"HAF": [ob(0.2, None)], "OAK": [ob(0.3, 800.0)]}
    assert rule_v2.predict(met, t) == {"grandview": True, "eaglespoint": False}
    assert rule_v2.predict({}, t) == {"grandview": False, "eaglespoint": False}


def test_grain_is_not_fog():
    """Dec 24 2026, 7:03am: ridges sharp, mast lost in sensor grain."""
    from forecast import webcam
    ev = pathlib.Path(__file__).resolve().parent.parent / "evidence"
    nk = webcam.CAMS["grandview"][0]
    def look(day):
        b = (ev / f"2026-12-{day}-grandview-nicholknob-cam01.jpg").read_bytes()
        return webcam.judge(b, webcam.aimed(b, nk))
    v = look(24)
    assert v[0] is None and "grainy" in v[2], v
    assert look(22)[0] == "clear"  # full light: still scored
    b = (ev / "2026-12-23-eaglespoint-sutrotower-cam02.jpg").read_bytes()
    assert webcam.judge(b, webcam.CAMS["eaglespoint"][0])[0] == "clear"  # a big landmark survives grain


def test_mast_line():
    """Dec 25 2026: grain passed for a clear mast, and Mt Tam saw the real one."""
    from forecast import webcam
    ev = pathlib.Path(__file__).resolve().parent.parent / "evidence"
    nk, _, mt = webcam.CAMS["grandview"]
    b = (ev / "2026-12-25-grandview-nicholknob-cam01.jpg").read_bytes()
    at = webcam.aimed(b, nk)
    assert webcam.judge(b, at)[0] == "clear"
    def beside(box, dx):
        return (box[0] + dx / 1920, box[1], box[2] + dx / 1920, box[3])
    fooled = 0
    for dx in range(30, 161, 10):  # same rows, empty sky
        away = {**at, "roi": beside(at["roi"], dx), "mast": beside(at["mast"], dx)}
        assert webcam.judge(b, away)[0] in (None, "socked"), dx
        away.pop("mast")
        fooled += webcam.judge(b, away)[0] == "clear"
    assert fooled, "this frame is here because edge detail alone was fooled"

    look = lambda t: (ev / "calibration" / f"20261225T{t}Z-mttam-cam01.jpg").read_bytes()
    light, dark = look("1506"), look("1445")
    assert webcam.judge(light, webcam.aimed(light, mt))[0] == "clear"
    v = webcam.judge(dark, webcam.aimed(dark, mt))
    assert v[0] is None and "never checked in fog" in v[2], v
    assert webcam.aimed(light, nk) is None  # another camera's bar never matches

    shot = lambda role, v: {"role": role, "verdict": v}
    c = webcam.combine
    assert c([shot("target", None), shot("backup", "clear")]) == "clear"
    assert c([shot("target", "socked"), shot("backup", None)]) == "socked"
    assert c([shot("backup", "clear"), shot("in_cloud", "socked")]) is None
    # 7:48am: a cloud between Nichol Knob and Sutro is not fog at Sutro
    f = lambda cam: (ev / "calibration" / f"20261225T1548Z-{cam['id']}.jpg").read_bytes()
    a, b = (shot(cam["role"], webcam.judge(f(cam), webcam.aimed(f(cam), cam))[0]) for cam in (nk, mt))
    assert (a["verdict"], b["verdict"]) == ("socked", "clear") and c([a, b]) is None
    assert c([shot("target", None), shot("backup", None)]) is None
