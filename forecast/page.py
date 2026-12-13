"""Static ledger page: docs/index.html, served by GitHub Pages."""
import csv
import html
import json
from datetime import datetime

from .rule import POSITIONS, PT


def _load(root):
    rows = []
    photos = {}
    pf = root / "photos.csv"
    if pf.exists():
        for r in csv.DictReader(pf.open()):
            photos[(r["date"], r["position"])] = r["verdict"].strip().lower()
    for p in sorted((root / "predictions").glob("*.json"), reverse=True):
        rec = json.loads(p.read_text())
        o = root / "outcomes" / p.name
        oj = json.loads(o.read_text()) if o.exists() else {}
        out = oj.get("airport_proxy", {})
        cams = oj.get("webcam", {})
        for pos, pr in rec["predictions"].items():
            rows.append({
                "date": rec["date"], "pos": pos, "rule": rec.get("rule", ""),
                "issued": rec["inputs"]["issued_utc"], "pr": pr,
                "proxy": out.get(pos), "photo": photos.get((rec["date"], pos)),
                "cam": (cams.get(pos) or {}).get("verdict"),
                "stamped": (p.parent / (p.name + ".ots")).exists(),
            })
    return rows


def _tally(rows, key):
    n = hit = 0
    for r in rows:
        truth = r[key]
        if key in ("photo", "cam"):
            truth = None if truth is None else truth != "clear"
        if truth is None:
            continue
        n += 1
        hit += r["pr"]["fog"] == truth
    return f"{hit} of {n}" if n else "nothing scored yet"


def build_page(root):
    rows = _load(root)
    e = html.escape
    trs = []
    for r in rows:
        pr = r["pr"]
        issued = datetime.fromisoformat(r["issued"]).astimezone(PT).strftime("%-I:%M %p")
        proxy = {True: "fog", False: "clear", None: "pending"}[r["proxy"]]
        photo = r["photo"] or "pending"
        verdict = ""
        cam = r["cam"] or "pending"
        if r["photo"] is not None:
            verdict = "right" if pr["fog"] == (r["photo"] != "clear") else "WRONG"
        elif r["cam"] is not None:
            verdict = "right" if pr["fog"] == (r["cam"] != "clear") else "WRONG"
        elif r["proxy"] is not None:
            verdict = "right" if pr["fog"] == r["proxy"] else "wrong"
        proof = (f'<a href="https://github.com/{{REPO}}/blob/main/predictions/{r["date"]}.json.ots">ots</a>'
                 if r["stamped"] else "")
        trs.append(
            f'<tr class="{"fog" if pr["fog"] else "clear"}">'
            f'<td>{e(r["date"])}</td><td>{e(POSITIONS[r["pos"]]["name"])}</td>'
            f'<td><b>{"FOG" if pr["fog"] else "CLEAR"}</b></td>'
            f'<td>{pr["points"]}/{pr["threshold"]}</td>'
            f'<td class="why">{e("; ".join(pr["reasons"]))}</td>'
            f'<td>{issued}</td><td>{proxy}</td><td>{e(cam)}</td><td>{e(photo)}</td>'
            f'<td class="v-{verdict.lower()}">{verdict}</td>'
            f'<td><a href="https://github.com/{{REPO}}/commits/main/predictions/{r["date"]}.json">history</a> {proof}</td></tr>')
    qs = "".join(f"<li><b>{e(p['name'])}.</b> {e(p['question'])}</li>" for p in POSITIONS.values())
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Indefinite Ceiling: forecast ledger</title>
<style>
body{{font:15px/1.5 ui-monospace,Menlo,monospace;margin:2rem auto;max-width:1100px;padding:0 1rem;color:#222;background:#f4f3ef}}
h1{{font-weight:400;letter-spacing:.04em}} table{{border-collapse:collapse;width:100%;font-size:13px}}
td,th{{text-align:left;padding:.35rem .5rem;border-bottom:1px solid #d8d6cf;vertical-align:top}}
th{{font-weight:400;color:#777}} tr.fog td:nth-child(3){{color:#556}} .why{{color:#666;max-width:320px}}
.v-wrong{{color:#a33;font-weight:700}} a{{color:#557}} .meta{{color:#777}}
</style></head><body>
<h1>INDEFINITE CEILING</h1>
<p>Each morning before dawn, a script reads public weather data and commits a yes or no fog forecast for two fixed camera positions in San Francisco. Predictions are never edited. Each one is stamped with OpenTimestamps and kept in git history, so its time of issue can be checked by anyone. The photograph decides; on days without one, a public webcam pointed at the same landmark does.</p>
<ul>{qs}</ul>
<p class="meta">Score against photographs: {_tally(rows, "photo")}. Against webcams, checked automatically at 7am and sunset: {_tally(rows, "cam")}. Against airport reports (Half Moon Bay and SFO, a stand-in until photos are scored): {_tally(rows, "proxy")}.</p>
<table><tr><th>date</th><th>position</th><th>forecast</th><th>points</th><th>why</th><th>issued</th><th>airports</th><th>webcam</th><th>photo</th><th>verdict</th><th>proof</th></tr>
{''.join(trs) or '<tr><td colspan="11">No predictions yet.</td></tr>'}
</table>
<p class="meta">Rule v1: +2 if Half Moon Bay or SFO reports a ceiling at or below 2,000 ft at issue time; +1 if SFO minus Sacramento sea level pressure is +1.0 mb or more (onshore); -2 if it is -1.5 mb or less (offshore); +1 if the last Oakland balloon shows an inversion based at or below 900 m and at least 2 C strong; +1 if SFO's temperature is within 3 F of its dewpoint. Fog if the points reach the threshold: 2 for Grand View, 4 for Eagle's Point. Data: NOAA via the Iowa Environmental Mesonet.</p>
</body></html>
"""
    (root / "docs").mkdir(exist_ok=True)
    import os
    doc = doc.replace("{REPO}", os.environ.get("GITHUB_REPOSITORY", "danbirman/indefinite-ceiling"))
    (root / "docs" / "index.html").write_text(doc)
