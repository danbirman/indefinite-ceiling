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
    assert "FOG" in h and "1 of 1" in h and "{REPO}" not in h
    print("ok", f, p)

test_all()


def test_webcam():
    import io
    from PIL import Image, ImageDraw, ImageFilter
    from forecast import webcam
    def frame(fog):
        im = Image.new("L", (200, 120), 150)
        d = ImageDraw.Draw(im)
        for x in (90, 100, 110):
            d.line((x, 10, x, 110), fill=40, width=2)  # a tower
        d.line((85, 30, 115, 30), fill=40, width=2)
        if fog:
            im = Image.blend(im.filter(ImageFilter.GaussianBlur(6)), Image.new("L", im.size, 200), fog)
        b = io.BytesIO(); im.save(b, "JPEG"); return b.getvalue()
    roi = (0.35, 0.0, 0.65, 0.5)
    ref = webcam.measure(frame(0), roi)["edges"]
    assert webcam.verdict(webcam.measure(frame(0), roi), ref)[0] == "clear"
    assert webcam.verdict(webcam.measure(frame(0.95), roi), ref)[0] == "socked"
    assert webcam.verdict(webcam.measure(frame(0), roi), None)[0] is None
    dark = io.BytesIO(); Image.new("L", (50, 50), 5).save(dark, "JPEG")
    assert webcam.verdict(webcam.measure(dark.getvalue(), roi), ref) == (None, "too dark")
    assert webcam.combine(["clear", "socked", "partial"]) == "partial"
    assert webcam.combine(["clear", "socked"]) == "socked"
    assert webcam.combine([None]) is None
