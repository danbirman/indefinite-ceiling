"""Rule v1. Four public signals, added up, compared to a threshold.

Kept deliberately dumb and legible: the ledger of misses is the artwork, so
anyone should be able to recompute a prediction by hand from the page.
"""
import math
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .data import ceiling_ft, slp_mb

PT = ZoneInfo("America/Los_Angeles")
RULE_VERSION = "v1"

POSITIONS = {
    "grandview": {
        "name": "Grand View Park, dawn",
        "question": "Is the top of Sutro Tower hidden from Grand View Park at 7am?",
        "lat": 37.756, "lon": -122.472,
        "verify": "07:00",
        "threshold": 2,
    },
    "eaglespoint": {
        "name": "Eagle's Point, evening",
        "question": "Is the Golden Gate Bridge's south tower hidden from Eagle's Point at sunset?",
        "lat": 37.787, "lon": -122.491,
        "verify": "sunset",
        # 4, not 3: set from the Nov 2023 to Dec 2026 backtest before the
        # first live prediction. Evening fog is a 12 hour forecast.
        "threshold": 4,
    },
}

# A ceiling at or below this hides Sutro's top (about 1,800 ft above sea level).
LOW_CEILING_FT = 1800
COAST = ["HAF", "SFO"]


def latest_before(obs, t, max_age_h=3):
    best = None
    for o in obs or []:
        if o["t"] <= t:
            best = o
        else:
            break
    if best and t - best["t"] <= timedelta(hours=max_age_h):
        return best
    return None


def nearest(obs, t, window_min=50):
    cands = [o for o in obs or [] if abs((o["t"] - t).total_seconds()) <= window_min * 60]
    return min(cands, key=lambda o: abs((o["t"] - t).total_seconds())) if cands else None


def marine_inversion(levels, max_base_m=1200):
    """Lowest elevated inversion under max_base_m: (base_m, strength_C) or None.

    Surface-based inversions (base under 60 m) are radiation inversions, the
    valley tule fog regime, and don't put cloud on the west side hills.
    """
    lv = [x for x in levels if x["h"] is not None and x["t"] is not None]
    if len(lv) < 3:
        return None
    sfc = lv[0]["h"]
    i = 0
    while i < len(lv) - 1:
        if lv[i]["h"] - sfc > max_base_m:
            break
        if lv[i + 1]["t"] > lv[i]["t"]:
            j = i
            while j < len(lv) - 1 and lv[j + 1]["t"] >= lv[j]["t"]:
                j += 1
            base, strength = lv[i]["h"] - sfc, lv[j]["t"] - lv[i]["t"]
            if base >= 60 and strength >= 1.0:
                return base, strength
            i = j
        i += 1
    return None


def features(metars, soundings, issue):
    """Everything the rule sees, as of `issue` (UTC). Nothing after it."""
    f = {"issued_utc": issue.isoformat()}
    # 1. current low ceiling on the coast
    ceils = {}
    for s in COAST:
        ob = latest_before(metars.get(s), issue)
        if ob:
            ceils[s] = ceiling_ft(ob)
            if s == "SFO":
                if ob["tmpf"] is not None and ob["dwpf"] is not None:
                    f["sfo_spread_f"] = round(ob["tmpf"] - ob["dwpf"], 1)
    f["ceilings_ft"] = ceils
    lows = [c for c in ceils.values() if c is not None]
    f["lowest_ceiling_ft"] = min(lows) if lows else None
    # 2. coast minus valley pressure gradient
    sfo, sac = latest_before(metars.get("SFO"), issue), latest_before(metars.get("SAC"), issue)
    p1, p2 = (slp_mb(sfo) if sfo else None), (slp_mb(sac) if sac else None)
    f["gradient_sfo_sac_mb"] = round(p1 - p2, 1) if p1 is not None and p2 is not None else None
    # 3. inversion from the last OAK balloon at least 2h old (data latency)
    snd = [(t, lv) for t, lv in soundings if t <= issue - timedelta(hours=2)]
    if snd:
        t, lv = snd[-1]
        f["sounding_utc"] = t.isoformat()
        inv = marine_inversion(lv)
        f["inversion_base_m"], f["inversion_strength_c"] = (
            (round(inv[0]), round(inv[1], 1)) if inv else (None, None))
    return f


def score(f):
    """Points for fog. Returns (points, reasons)."""
    pts, why = 0, []
    c = f.get("lowest_ceiling_ft")
    if c is not None and c <= 2000:
        pts += 2
        why.append(f"+2 ceiling {int(c):,} ft on the coast now")
    g = f.get("gradient_sfo_sac_mb")
    if g is not None:
        if g >= 1.0:
            pts += 1
            why.append(f"+1 onshore gradient {g:+.1f} mb")
        elif g <= -1.5:
            pts -= 2
            why.append(f"-2 offshore gradient {g:+.1f} mb")
    b, s = f.get("inversion_base_m"), f.get("inversion_strength_c")
    if b is not None and b <= 900 and s >= 2.0:
        pts += 1
        why.append(f"+1 marine inversion at {b} m, {s:+.1f} C")
    sp = f.get("sfo_spread_f")
    if sp is not None and sp <= 3.0:
        pts += 1
        why.append(f"+1 SFO near saturation ({sp} F spread)")
    if not why:
        why.append("no fog signals")
    return pts, why


def predict(f, pos):
    pts, why = score(f)
    th = POSITIONS[pos]["threshold"]
    missing = [k for k in ("lowest_ceiling_ft", "gradient_sfo_sac_mb", "inversion_base_m")
               if k not in f]
    return {"fog": pts >= th, "points": pts, "threshold": th, "reasons": why,
            "missing_inputs": missing}


# ---- verification -------------------------------------------------------

def sunset_local(d, lat, lon):
    """NOAA approximation, good to a couple of minutes."""
    n = d.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1 + 0.5)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    ha = math.degrees(math.acos(math.cos(math.radians(90.833)) /
                                (math.cos(math.radians(lat)) * math.cos(decl))
                                - math.tan(math.radians(lat)) * math.tan(decl)))
    utc_min = 720 - 4 * (lon - ha) - eqt
    t = datetime(d.year, d.month, d.day, tzinfo=timezone.utc) + timedelta(minutes=utc_min)
    return t.astimezone(PT)


def verify_time(d, pos):
    p = POSITIONS[pos]
    if p["verify"] == "sunset":
        return sunset_local(d, p["lat"], p["lon"]).astimezone(timezone.utc)
    hh, mm = map(int, p["verify"].split(":"))
    return datetime.combine(d, time(hh, mm), PT).astimezone(timezone.utc)


def airport_truth(metars, t):
    """Proxy outcome until photographs are scored: low ceiling or fog at
    Half Moon Bay or SFO within 50 minutes of the verify time."""
    seen = False
    for s in COAST:
        ob = nearest(metars.get(s), t)
        if not ob:
            continue
        seen = True
        c = ceiling_ft(ob)
        if (c is not None and c <= LOW_CEILING_FT) or (ob["vsby"] is not None and ob["vsby"] <= 1.0):
            return True
    return False if seen else None
