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
        out, cams = oj.get("airport_proxy", {}), oj.get("webcam", {})
        for pos, pr in rec["predictions"].items():
            rows.append({
                "date": rec["date"], "pos": pos, "rule": rec.get("rule", ""),
                "issued": rec["inputs"]["issued_utc"], "pr": pr,
                "proxy": out.get(pos), "photo": photos.get((rec["date"], pos)),
                "cam": (cams.get(pos) or {}).get("verdict"),
                "camrec": cams.get(pos),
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
    return (hit, n)


POS_SHORT = {"grandview": "Grand View Park", "eaglespoint": "Eagle's Point"}
POS_WHEN = {"grandview": "dawn", "eaglespoint": "sunset"}


def _verdict(r):
    if r["photo"] is not None:
        return ("right" if r["pr"]["fog"] == (r["photo"] != "clear") else "wrong"), "photograph"
    if r["cam"] is not None:
        return ("right" if r["pr"]["fog"] == (r["cam"] != "clear") else "wrong"), "webcam"
    if r["proxy"] is not None:
        return ("right" if r["pr"]["fog"] == r["proxy"] else "wrong"), "airport"
    return None, None


def _frame(r, gh):
    """The day's webcam frame for this row, linked to the full-size original."""
    c = r.get("camrec") or {}
    shots = [s for s in c.get("shots", []) if s.get("thumb")]
    # The frame that decided comes first; a target that could not say, next.
    shots.sort(key=lambda s: (s.get("role") == "in_cloud", not s.get("verdict")))
    if not shots:
        return ""
    s = shots[0]
    when = ""
    if c.get("grabbed_utc"):
        when = datetime.fromisoformat(c["grabbed_utc"]).astimezone(PT).strftime("%-I:%M %p").lower()
    e = html.escape
    alt = f'Webcam frame, {s.get("where", s["cam"])}{", " + when if when else ""}'
    full = f'{gh}/blob/main/{s["frame"]}' if s.get("frame") else s["thumb"]
    return (f'<a class="frame" href="{e(full)}"><img src="{e(s["thumb"])}" width="240" height="135" '
            f'loading="lazy" alt="{e(alt)}"></a>'
            f'<span class="pts">{e(when + ", " if when else "")}{e(s.get("credit", "ALERTCalifornia | UC San Diego"))}</span>')


def _day(d):
    return datetime.fromisoformat(d).strftime("%a %-d %b %Y")


def build_page(root):
    import os
    rows = _load(root)
    e = html.escape
    repo = os.environ.get("GITHUB_REPOSITORY", "danbirman/indefinite-ceiling")
    gh = f"https://github.com/{repo}"

    # latest day, shown large
    latest = ""
    if rows:
        d = rows[0]["date"]
        today = [r for r in rows if r["date"] == d]
        issued = datetime.fromisoformat(today[0]["issued"]).astimezone(PT).strftime("%-I:%M %p").lower()
        cells = "".join(
            f'<div class="call"><p class="where">{e(POS_SHORT[r["pos"]])}, {POS_WHEN[r["pos"]]}</p>'
            f'<p class="word">{"Fog" if r["pr"]["fog"] else "Clear"}</p>'
            f'<p class="q">{e(POSITIONS[r["pos"]]["question"])}</p></div>' for r in today)
        latest = (f'<section class="latest" aria-labelledby="latest-h">'
                  f'<h2 id="latest-h">{_day(d)}<span>Issued {issued} Pacific</span></h2>'
                  f'<div class="calls">{cells}</div></section>')
    else:
        latest = ('<section class="latest"><h2>No forecast yet<span>The first one issues at 4:15 am Pacific on Mon 14 Dec 2026</span></h2></section>')

    # ledger
    trs = []
    prev = None
    for r in rows:
        pr = r["pr"]
        first = r["date"] != prev
        prev = r["date"]
        v, by = _verdict(r)
        obs = r["photo"] or r["cam"] or ({True: "fog", False: "clear", None: ""}[r["proxy"]])
        obs_note = by or ""
        proof = f'<a href="{gh}/blob/main/predictions/{r["date"]}.json">record</a>'
        if r["stamped"]:
            proof += f' <a href="{gh}/blob/main/predictions/{r["date"]}.json.ots">stamp</a>'
        trs.append(
            f'<tr role="row" class="{v or "open"}{" first" if first else ""}">'
            f'<td role="cell" class="date{"" if first else " same"}" data-l="Date">{_day(r["date"])}</td>'
            f'<td role="cell" class="pos" data-l="Position">{e(POS_SHORT[r["pos"]])}</td>'
            f'<td role="cell" class="fc" data-l="Forecast"><span class="w">{"fog" if pr["fog"] else "clear"}</span>'
            f'<span class="pts">{pr["points"]} pt{"" if abs(pr["points"]) == 1 else "s"}, fog at {pr["threshold"]}</span></td>'
            f'<td role="cell" class="obs" data-l="Observed">{e(obs) or "<span class=dim>pending</span>"}'
            f'{f"<span class=pts>{obs_note}</span>" if obs_note else ""}{_frame(r, gh)}</td>'
            f'<td role="cell" class="v" data-l="Verdict">{"<strong>wrong</strong>" if v == "wrong" else (v or "")}</td>'
            f'<td role="cell" class="why" data-l="Reasoning">{e("; ".join(pr["reasons"]))}</td>'
            f'<td role="cell" class="proof" data-l="Proof">{proof}</td></tr>')
    ph, pn = _tally(rows, "photo")
    ch, cn = _tally(rows, "cam")
    ah, an = _tally(rows, "proxy")
    score = (f'<p class="score"><span>{ph}</span> right of {pn} judged by photograph. '
             f'<span>{ch}</span> of {cn} by webcam. '
             f'<span>{ah}</span> of {an} by airport report.</p>' if rows else "")
    table = ""
    if rows:
        table = f"""<section aria-labelledby="ledger-h"><h2 id="ledger-h" class="label">Ledger</h2>{score}
<table role="table" aria-labelledby="ledger-h"><thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">Date</th><th role="columnheader" scope="col">Position</th><th role="columnheader" scope="col">Forecast</th><th role="columnheader" scope="col">Observed</th><th role="columnheader" scope="col">Verdict</th><th role="columnheader" scope="col">Reasoning</th><th role="columnheader" scope="col">Proof</th></tr></thead>
<tbody role="rowgroup">{''.join(trs)}</tbody></table></section>"""

    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Indefinite Ceiling</title>
<meta name="description" content="A daily fog forecast for two fixed positions in San Francisco, published before dawn and scored against photographs.">
<meta property="og:title" content="Indefinite Ceiling">
<meta property="og:description" content="A daily fog forecast, published before dawn, scored against photographs.">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect width='16' height='16' fill='%23e9e7e1'/%3E%3Crect y='6' width='16' height='4' fill='%23a8a59c'/%3E%3C/svg%3E">
<style>
:root{{--bg:#eeece6;--ink:#1d1d1b;--mid:#55534d;--rule:#cfccc3;--wrong:#8c2a1c;
--serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
--mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace}}
@media (prefers-color-scheme:dark){{:root{{--bg:#151514;--ink:#e6e3dc;--mid:#a29f97;--rule:#34332f;--wrong:#e0806e}}}}
*{{box-sizing:border-box}}
html{{background:var(--bg);color:var(--ink)}}
body{{margin:0 auto;max-width:72rem;padding:clamp(1.5rem,5vw,4.5rem) clamp(1.25rem,4vw,3rem) 4rem;font:1.0625rem/1.55 var(--serif);font-variant-numeric:oldstyle-nums}}
a{{color:inherit;text-decoration-thickness:1px;text-underline-offset:.18em;text-decoration-color:var(--mid)}}
a:hover{{text-decoration-color:var(--ink)}} a:focus-visible{{outline:2px solid var(--ink);outline-offset:2px}}
header{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,26rem);gap:1rem 3rem;align-items:end;border-bottom:1px solid var(--ink);padding-bottom:1.5rem}}
h1{{font-weight:400;font-size:clamp(2rem,5vw,3.25rem);line-height:1;letter-spacing:-.01em;margin:0}}
.intro{{margin:0;color:var(--mid);max-width:34em}}
h2{{font-weight:400}}
.label{{font:.75rem/1 var(--mono);text-transform:uppercase;letter-spacing:.12em;color:var(--mid);margin:0 0 1rem}}
.latest{{padding:2.5rem 0 3rem;border-bottom:1px solid var(--rule)}}
.latest h2{{font-size:1.125rem;margin:0 0 1.75rem;display:flex;flex-wrap:wrap;gap:.25rem 1rem;align-items:baseline}}
.latest h2 span{{font:.8125rem var(--mono);color:var(--mid)}}
.calls{{display:grid;grid-template-columns:repeat(auto-fit,minmax(16rem,1fr));gap:2rem 3rem}}
.call p{{margin:0}} .where{{font:.75rem var(--mono);text-transform:uppercase;letter-spacing:.12em;color:var(--mid)}}
.word{{font-size:clamp(3.5rem,11vw,6.5rem);line-height:1;letter-spacing:-.03em;margin:.4rem 0 .75rem!important}}
.q{{color:var(--mid);max-width:24em;font-size:.9375rem}}
section+section{{margin-top:3rem}}
.score{{margin:0 0 1.5rem;color:var(--mid)}} .score span{{color:var(--ink);font-variant-numeric:lining-nums tabular-nums}}
table{{width:100%;border-collapse:collapse;font:.8125rem/1.45 var(--mono);font-variant-numeric:tabular-nums}}
th{{text-align:left;font-weight:400;color:var(--mid);text-transform:uppercase;letter-spacing:.1em;font-size:.6875rem;padding:0 1rem .6rem 0;border-bottom:1px solid var(--ink)}}
td{{padding:.7rem 1rem .7rem 0;vertical-align:top}}
.date{{white-space:nowrap}} .pts{{display:block;color:var(--mid);font-size:.6875rem}}
.fc .w{{text-transform:uppercase;letter-spacing:.06em}} tbody{{border-bottom:1px solid var(--rule)}} .v{{color:var(--mid)}}
.why{{color:var(--mid);max-width:22rem}}
.frame{{display:block;margin:.5rem 0 .25rem;width:240px;max-width:100%}} .frame img{{display:block;width:100%;height:auto;border:1px solid var(--rule)}} .proof{{white-space:nowrap}} .dim{{color:var(--mid)}}
tr.wrong .v,tr.wrong .w{{color:var(--wrong)}} tr.wrong .w{{text-decoration:line-through;text-decoration-thickness:1px}}
.same{{color:transparent}} tbody tr.first td{{border-top:1px solid var(--rule)}}
.proof a+a{{margin-left:.6em}}
.method{{margin-top:4rem;padding-top:1.5rem;border-top:1px solid var(--rule);display:grid;grid-template-columns:repeat(auto-fit,minmax(18rem,1fr));gap:1.5rem 3rem;font-size:.875rem;color:var(--mid)}}
.method p{{margin:0}} .method h2{{color:var(--ink)}}
@media (max-width:46rem){{
 header{{grid-template-columns:1fr}}
 thead{{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}}
 table,tbody,tr,td{{display:block}}
 tr{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-template-areas:"date date" "pos v" "fc obs" "why why" "proof proof";gap:.3rem 1rem;padding:.6rem 0 .4rem}}
 tbody tr.first{{border-top:1px solid var(--rule);padding-top:1.1rem}} tbody tr.first td{{border-top:0}}
 td{{padding:0}} td:empty,.same{{display:none}}
 .date{{grid-area:date;font:1rem var(--serif);margin-bottom:.35rem}} .pos{{grid-area:pos;color:var(--ink)}}
 .v{{grid-area:v;text-align:right}} .fc{{grid-area:fc}} .obs{{grid-area:obs}}
 .fc::before,.obs::before{{content:attr(data-l);display:block;font-size:.625rem;text-transform:uppercase;letter-spacing:.1em;color:var(--mid)}}
 .why{{grid-area:why;font-size:.75rem;max-width:none;margin-top:.2rem}}
 .proof{{grid-area:proof}} .proof a{{display:inline-block;padding:.6rem .4rem .6rem 0;margin:-.35rem 0}}
}}
</style></head><body>
<header>
<h1>Indefinite Ceiling</h1>
<p class="intro">Each morning before dawn, a script reads public weather data and commits a yes or no fog forecast for two fixed camera positions in San Francisco. The forecast is never edited. A photograph taken from the same spot decides whether it was right.</p>
</header>
<main>
{latest}
{table}
</main>
<footer class="method">
<div><h2 class="label">Rule v1</h2><p>Two points if Half Moon Bay or SFO reports a ceiling at or below 2,000 ft at issue time. One point if pressure at SFO is at least 1.0 mb above Sacramento (onshore flow). Minus two if it is 1.5 mb or more below. One point for an inversion based at or below 900 m and at least 2&#8239;&deg;C strong on the last Oakland balloon. One point if SFO is within 3&#8239;&deg;F of saturation. Fog at 2 points for Grand View Park and 4 for Eagle's Point.</p></div>
<div><h2 class="label">Proof</h2><p>Each forecast is a file committed once before dawn, with its issue time recorded, kept in <a href="{gh}/commits/main/predictions">git history</a> and stamped with <a href="https://opentimestamps.org">OpenTimestamps</a>, which anchors it to the Bitcoin chain within hours. Anyone can check when it was written.</p></div>
<div><h2 class="label">Scoring</h2><p>Photographs are judged clear, partial or socked in. Partial and socked in count as fog. On days without a photograph, a public wildfire camera judges at 7 am and at sunset: Nichol Knob's view of Sutro Tower, and the camera at Sutro's base looking at the Golden Gate (images: ALERTCalifornia | UC San Diego). Failing that, airport reports from Half Moon Bay and SFO stand in. Data: NOAA, through the <a href="https://mesonet.agron.iastate.edu">Iowa Environmental Mesonet</a>. Source on <a href="{gh}">GitHub</a>.</p></div>
</footer>
</body></html>
"""
    (root / "docs").mkdir(exist_ok=True)
    (root / "docs" / "index.html").write_text(doc)
