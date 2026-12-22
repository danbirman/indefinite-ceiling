# Camera: from one set of raw frames to measurements

`fogset.py` reads one set of Canon 6D raw frames shot through bandpass filters and a rotating linear polarizer. For each band it reports brightness, degree of linear polarization (DoLP) and polarization angle, each with its error.

**Status: tested on synthetic frames only. No real 6D file has been through it.** See [What is unproven](#what-is-unproven).

```
pip install -r camera/requirements.txt
python -m camera.fogset analyze path/to/set --roi sky=1500,1200,900,900
```

## Shooting order

| Frames | Filter | Polarizer |
| --- | --- | --- |
| 1 to 3 | 450 | H, V, 45° |
| 4 to 6 | none | H, V, 45° |
| 7 to 9 | 550 | H, V, 45° |
| 10 to 12 | 650 | H, V, 45° |
| 13 to 15 | 850 | H, V, 45° |
| 16 | 450 | H again, the drift check |

The script works out which frame is which from the count:

| Count | Read as |
| --- | --- |
| 16 | the full set |
| 15 | the full set without the repeat |
| 14 | one 850 frame, polarizer left at H, plus the repeat |
| 13 | no 850 frames, plus the repeat |
| 12 | no 850 frames, no repeat |

If a filter was not shot, say so with `--without 550` (repeat it for more than one). Do this on the first run: 13 frames without 550 look the same as 13 without 850.

It writes its reading to `frames.csv` (`file,band,pol`). Edit that file if a frame was lost or shot out of order; it is never overwritten. Bands are `450 550 650 850 open`, and polarizer positions are `H V D none` (`D` is 45°). An optional `shutter` column, in seconds, is for bulb exposures.

## Folder layout

```
set/
  raw/          the frames, never modified
  darks/        cap on, 5 or more at each shutter time used, same ISO
  flats/450/    evenly lit white, 5 or more per band; also 550, 650, 850, open
  config.json   optional
  frames.csv    written on first run
  analysis/     results.json, results.csv, summary.txt, one map per band
```

`--darks` and `--flats` point at shared folders. Shoot flats at f/8 with the filter seated as in the set. Light them through white paper or a diffuser, never from bare sky: sky light is polarized.

`--roi name=x,y,w,h` picks a box to measure, in sensor pixels, and can be repeated. The default is the middle of the frame. Boxes named `sky` and `target` also give the target's contrast against the sky.

## What it does

1. Subtracts the matching dark and masks hot pixels. Without a dark it uses the black level in the file and says so.
2. Takes blue photosites for 450, green for 550, red for 650, and all four for 850 and no filter. No demosaicing, white balance or tone curve.
3. Divides by the flat, which is scaled to 1 at the center.
4. Divides by shutter time and ISO. Shutter labels are rounded, so 1/60 is treated as 1/64 and 30s as 32s.
5. Solves for S0, S1 and S2 per band. H + V is the brightness with no polarizer.
6. Compares frame 16 with frame 1, over the box and its four quarters, and takes the largest change as the drift.

**Reading the result.** `noise` is photon noise. `drifterr` is the worst error in DoLP if the brightness change seen over the whole set had happened inside one band's three frames. A band is called polarized only when DoLP exceeds three times the noise plus the drift error. Without a repeat frame it never makes that call. Drift over 3% flags the set.

**Angle** is measured counterclockwise from horizontal, looking at the scene: 0 is horizontal, 90 is vertical. If your 45° mark leans the other way, set `"pol_angles": {"D": 135}`, or every angle comes out mirrored.

It also warns about clipping, weak signal, camera movement (`--align` undoes it within a band), and frames whose color doesn't match their filter label.

## Settings

`config.json`, all optional:

```json
{
  "pol_angles": {"D": 135},
  "polarizer_efficiency": {"450": 0.98, "850": null},
  "response": {"450": 0.4, "550": 1.0, "650": 0.8},
  "rois": {"sky": [1500, 1200, 900, 900]},
  "drift_limit": 0.03
}
```

- `polarizer_efficiency`: `null` means the polarizer does nothing in that band, so only brightness is reported. A band left out is treated as perfect and marked `efficiency unverified`; a weak polarizer then makes DoLP read low.
- `response`: camera, lens and filter response per band. Until this is measured, band ratios compare one day with another but are not a true spectrum, and no spectral exponent is given.

**Glare test for the polarizer.** Shoot a lamp's reflection off a level glass tabletop at about 55° from perpendicular, at H and at V, once per band. Use a halogen or incandescent lamp, or a candle: household LEDs emit almost nothing at 850.

```
python -m camera.fogset glare H.CR2 V.CR2 --band 850 --roi x,y,w,h
```

It also checks the marks: glare off a level surface is brightest at H. Don't use a window for this, because an upright pane with the lamp to one side gives vertical glare. If V is brighter, the script says so.

It prints a minimum efficiency, because the glare itself is never perfectly polarized. Over 90% passes. Use it as pass or fail, not as the number for `polarizer_efficiency`.

## What is unproven

The tests build scenes from Malus's law, add noise, dark current, hot pixels, corner darkening and drift, write them as Bayer DNG files and check that the known answers come back. That proves the arithmetic. These need real frames:

- **Reading a 6D .CR2:** black level, clipping level, Bayer layout and shutter time come from LibRaw. Check them on the first file.
- **Which color each filter lands in** on this full-spectrum sensor, especially 850.
- **The polarizer** at 450 and 850, and the direction of its 45° mark.
- **Linearity and shutter times.** Shoot one steady lamp at several shutter speeds: brightness per second should stay constant.
- **False polarization** from the optics. Shoot an unpolarized, diffused lamp at H, V and 45°: DoLP should be near zero in every band, and whatever is left is the floor.
- **Fog motion.** The synthetic drift is a steady change in brightness. Real fog moves in patches, and one repeat frame can miss a change that reverses.
- **The 3% drift limit** and the other thresholds are guesses until there are several sets.

It does not classify haze or fog. It gives the numbers that would need.

## Tests

```
pip install pytest
python -m pytest tests/test_camera.py
```
