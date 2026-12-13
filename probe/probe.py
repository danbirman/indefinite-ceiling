"""One-off camera survey: lists public webcams near Sutro Tower and the
Golden Gate and saves their current frames under probe/out for review."""
import json, pathlib, urllib.request, csv
OUT = pathlib.Path("probe/out"); OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "indefinite-ceiling fog study (github.com/danbirman/indefinite-ceiling)"}
def get(url, t=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=t).read()
log = open(OUT / "log.txt", "w")
def p(*a):
    print(*a); print(*a, file=log); log.flush()
# Caltrans District 4: SF and southern Marin
try:
    d = json.loads(get("https://cwwp2.dot.ca.gov/data/d4/cctv/cctvStatusD04.json"))
    rows = []
    for c in d["data"]:
        c = c["cctv"]; l = c["location"]
        try: lat, lon = float(l["latitude"]), float(l["longitude"])
        except Exception: continue
        if not (37.70 <= lat <= 37.88 and -122.53 <= lon <= -122.40): continue
        url = c["imageData"]["static"]["currentImageURL"]
        rows.append([c["index"], l["locationName"], lat, lon, l.get("direction", ""), c.get("inService"), url])
        try: (OUT / f"ct_{c['index']}.jpg").write_bytes(get(url))
        except Exception as e: p("caltrans img fail", c["index"], e)
    with open(OUT / "caltrans.csv", "w") as f: csv.writer(f).writerows(rows)
    p("caltrans cams in box:", len(rows))
except Exception as e:
    p("caltrans list fail", e)
# ALERTCalifornia
for u in ["https://cameras.alertcalifornia.org/public-camera-data/all_cameras-v3.json",
          "https://cameras.alertcalifornia.org/public-camera-data/all_cameras-v2.json"]:
    try:
        j = json.loads(get(u)); p("ok", u)
        feats = j.get("features", []) if isinstance(j, dict) else j
        n = 0
        for ft in feats:
            pr = ft.get("properties", ft); g = (ft.get("geometry") or {}).get("coordinates")
            try:
                lon, lat = (float(g[0]), float(g[1])) if g else (float(pr["longitude"]), float(pr["latitude"]))
            except Exception: continue
            if not (37.55 <= lat <= 38.0 and -122.75 <= lon <= -122.2): continue
            cid = pr.get("id") or pr.get("name")
            p("AC", cid, lat, lon, json.dumps(pr)[:300])
            try:
                (OUT / f"ac_{cid}.jpg").write_bytes(get(f"https://cameras.alertcalifornia.org/public-camera-data/{cid}/latest-frame.jpg")); n += 1
            except Exception as e: p("ac img fail", cid, e)
        p("AC frames", n); break
    except Exception as e:
        p("fail", u, e)
