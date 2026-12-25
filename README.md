# Indefinite Ceiling: forecast instrument

Every morning before dawn (first attempt 3:41am PST), GitHub Actions reads public weather data and commits a yes or no fog forecast for two fixed camera positions. Nobody touches it. The ledger page is `docs/index.html` (GitHub Pages, from `/docs` on `main`).

**Questions**
- Grand View Park, dawn: is the top of Sutro Tower hidden at 7am?
- Eagle's Point, evening: is the Golden Gate Bridge's south tower hidden at sunset?

**Rule v1** (in `forecast/rule.py`): +2 for a ceiling at or below 2,000 ft at Half Moon Bay or SFO at issue time, +1 for an onshore SFO minus Sacramento pressure gradient of +1.0 mb or more, -2 for offshore at -1.5 mb or less, +1 for an Oakland balloon inversion based at or below 900 m and at least 2 C strong, +1 for SFO within 3 F of saturation. Fog at 2 points for Grand View, 4 for Eagle's Point.

**Rule v2** (in `forecast/rule_v2.py`) is a candidate and is not live. It ties persistence at dawn and catches more winter evening fog than v1, with more false alarms. Results and limits: `backtest/v2.md`.

**Why it can't be edited after the fact**
1. `predictions/DATE.json` is written once; the job refuses to rewrite it or to issue after 7am.
2. Each file gets an OpenTimestamps proof (`.ots`), anchored to Bitcoin within hours. Verify with `ots verify predictions/DATE.json.ots`.
3. Git history and the public Actions logs show when every commit landed.

**Scoring**
- `outcomes/` is filled automatically from airport reports (a stand-in).
- Webcams score every day without anyone there (`forecast/webcam.py`, workflow `webcam`, every 10 minutes around 7am and sunset). ALERTCalifornia wildfire cameras: Nichol Knob in Richmond sees Sutro's mast for Grand View; the camera at Sutro Tower's base looks straight at the Golden Gate for Eagle's Point, and doubles as an in-cloud sensor for Grand View (if rooftops a kilometre below it vanish, Sutro's top is in cloud). A frame counts only if the camera's printed pan/tilt matches a resting aim we have checked (Nichol Knob has two since an operator nudged it on Dec 15 2026). Verdict = how much edge detail survives in a box on the landmark, against the clear frame in `forecast/refs/`. Two guards keep fog at the camera from being read as fog at the landmark: Nichol Knob checks its own foreground, and the Sutro camera checks that the Marin ridge is still visible before calling itself in cloud. A frame too grainy to show even a clear landmark gives no verdict, and the job waits for more light. At Grand View, Nichol Knob also has to find a straight dark line where the mast stands before it says clear or partial, because dawn grain alone can pass for detail. If Nichol Knob gives no verdict, a camera on Mt Tam looks for the same line. It has never been checked in fog, so it can say clear and nothing else. If it sees the mast while another camera says fog, nothing is recorded and the job looks again: a cloud on the 19 km line from Nichol Knob can hide the mast without any fog at Sutro. Before daylight, night-mode frames never score a landmark, and city lights below the Sutro camera rule out cloud around it. Frames are kept in `evidence/`. Credit: ALERTCalifornia | UC San Diego (public use with credit; their FAQ says non-commercial).
- The real verdict is the photo. Add a line to `photos.csv`: `2026-12-14,grandview,clear` (verdicts: clear, partial, socked). Partial and socked count as fog. A photo outranks the webcam.

**Backtest**: Actions tab, `backtest`, Run workflow. Results land in `backtest/summary.md`.

Data: NOAA METARs and Oakland radiosondes via the Iowa Environmental Mesonet.
