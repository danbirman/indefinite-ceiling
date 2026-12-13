# Indefinite Ceiling: forecast instrument

Every morning at 4:15am Pacific, GitHub Actions reads public weather data and commits a yes or no fog forecast for two fixed camera positions. Nobody touches it. The ledger page is `docs/index.html` (GitHub Pages, from `/docs` on `main`).

**Questions**
- Grand View Park, dawn: is the top of Sutro Tower hidden at 7am?
- Eagle's Point, evening: is the Golden Gate Bridge's south tower hidden at sunset?

**Rule v1** (in `forecast/rule.py`): +2 for a ceiling at or below 2,000 ft at Half Moon Bay or SFO at issue time, +1 for an onshore SFO minus Sacramento pressure gradient of +1.0 mb or more, -2 for offshore at -1.5 mb or less, +1 for an Oakland balloon inversion based at or below 900 m and at least 2 C strong, +1 for SFO within 3 F of saturation. Fog at 2 points for Grand View, 4 for Eagle's Point.

**Why it can't be edited after the fact**
1. `predictions/DATE.json` is written once; the job refuses to rewrite it or to issue after 7am.
2. Each file gets an OpenTimestamps proof (`.ots`), anchored to Bitcoin within hours. Verify with `ots verify predictions/DATE.json.ots`.
3. Git history and the public Actions logs show when every commit landed.

**Scoring**
- `outcomes/` is filled automatically from airport reports (a stand-in).
- The real verdict is the photo. Add a line to `photos.csv`: `2026-12-14,grandview,clear` (verdicts: clear, partial, socked). Partial and socked count as fog.

**Backtest**: Actions tab, `backtest`, Run workflow. Results land in `backtest/summary.md`.

Data: NOAA METARs and Oakland radiosondes via the Iowa Environmental Mesonet.
