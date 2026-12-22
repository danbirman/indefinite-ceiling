"""Rule v2, a candidate. NOT live: the daily job still issues rule v1.

Two sentences, one per position.

  Grand View, dawn: fog if there is a ceiling at or below 1,800 ft at Half Moon
  Bay or SFO now, or at or below 1,000 ft at Oakland.

  Eagle's Point, evening: fog if a ceiling at or below 1,800 ft at Half Moon Bay
  or SFO has held for the past hour, and the dew point at Oakland is 45 F or
  more. Humid sea air keeps its cloud through the day; dry air burns it off.

Both were chosen on Jan 2013 to Oct 2023 only. See backtest/v2.md.
"""
from datetime import timedelta

from .data import ceiling_ft
from .rule import COAST, latest_before

COAST_FT, OAKLAND_FT, DEW_F = 1800, 1000, 45


def _low(metars, stations, t, limit):
    for s in stations:
        ob = latest_before(metars.get(s), t, 2)
        c = ceiling_ft(ob) if ob else None
        if c is not None and c <= limit:
            return True
    return False


def predict(metars, issue):
    """{position: fog?} from airport reports up to `issue` (UTC)."""
    now = _low(metars, COAST, issue, COAST_FT)
    held = now and _low(metars, COAST, issue - timedelta(hours=1), COAST_FT)
    oak = latest_before(metars.get("OAK"), issue, 2)
    humid = bool(oak and oak["dwpf"] is not None and oak["dwpf"] >= DEW_F)
    return {"grandview": now or _low(metars, ["OAK"], issue, OAKLAND_FT),
            "eaglespoint": held and humid}
