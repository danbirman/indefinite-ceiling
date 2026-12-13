"""Camera survey, round 2: does each ALERTCalifornia cam near the targets hold
still or sweep? Samples full metadata and frames every 90 s for 24 minutes."""
import json, pathlib, time, urllib.request
OUT = pathlib.Path("probe/out2"); OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "indefinite-ceiling fog study (github.com/danbirman/indefinite-ceiling)"}
def get(url, t=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=t).read()
WANT = ["sutrotower-cam01", "sutrotower-cam02", "wolfbackridge-cam01", "mttam-cam01",
        "sanbrunomtn-cam01", "grizzlypeakkpfa-cam01", "nicholknob-cam01", "muirbeach-cam01",
        "vollmertowertop-cam02", "sweeneyridge-cam01", "skylinecollege-cam01"]
meta = open(OUT / "meta.jsonl", "w")
for k in range(16):
    t = time.strftime("%H%M%S", time.gmtime())
    try:
        j = json.loads(get("https://cameras.alertcalifornia.org/public-camera-data/all_cameras-v3.json"))
        for ft in j["features"]:
            pr = ft["properties"]
            if pr.get("id") in WANT:
                meta.write(json.dumps({"t": t, **pr, "geom": ft.get("geometry")}) + "\n")
    except Exception as e:
        print("list fail", e)
    if k % 4 == 0:
        for cid in WANT:
            try: (OUT / f"{cid}_{t}.jpg").write_bytes(get(f"https://cameras.alertcalifornia.org/public-camera-data/{cid}/latest-frame.jpg"))
            except Exception as e: print("img fail", cid, e)
    meta.flush(); time.sleep(90)
