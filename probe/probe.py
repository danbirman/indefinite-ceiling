"""Live check of the webcam scorer from GitHub Actions: calibrate, then a
pretend capture with the verify time set to now."""
import json, pathlib, sys
from datetime import datetime, timezone
sys.path.insert(0, ".")
from forecast import webcam
webcam.calibrate()
now = datetime.now(timezone.utc)
for pos in webcam.CAMS:
    print(pos, json.dumps(webcam.capture("probe", pos, now, now), indent=1))
