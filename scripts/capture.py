#!/usr/bin/env python3
"""Download the Hamilton Plains flood camera images during daylight.

Saves a frame only when the image has changed, writes it to ./out/ for
upload as a GitHub Release asset, and records it in the data folder
(DATA_DIR) that the viewer reads.
"""
import hashlib
import json
import math
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

CAMERAS = {
    "North": "https://public.disasterwatch-iotp.com.au/prospectpublicimages/712/North.jpeg",
    "South": "https://public.disasterwatch-iotp.com.au/prospectpublicimages/713/South.jpeg",
}
LAT, LON = -20.37, 148.60          # Hamilton Plains, approx.
LOCAL_TZ = timezone(timedelta(hours=10))  # Queensland, no daylight saving
SUN_MIN_ELEVATION = float(os.environ.get("SUN_MIN_ELEVATION", "-3"))  # degrees
FORCE = os.environ.get("FORCE", "").lower() in ("1", "true", "yes")
REPO = os.environ.get("GITHUB_REPOSITORY", "OWNER/REPO")
DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
OUT_DIR = Path(os.environ.get("OUT_DIR", "out"))


def sun_elevation(dt_utc: datetime, lat: float, lon: float) -> float:
    """Approximate solar elevation in degrees (NOAA formula)."""
    doy = dt_utc.timetuple().tm_yday
    hour = dt_utc.hour + dt_utc.minute / 60 + dt_utc.second / 3600
    g = 2 * math.pi / 365 * (doy - 1 + (hour - 12) / 24)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    tst = hour * 60 + eqtime + 4 * lon
    ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cos_zen = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return 90 - math.degrees(math.acos(max(-1.0, min(1.0, cos_zen))))


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1) + "\n")


def fetch(url: str):
    req = urllib.request.Request(
        f"{url}?nocache={int(datetime.now().timestamp())}",
        headers={"User-Agent": "flood-timelapse (personal archive)", "Cache-Control": "no-cache"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(), r.headers.get("Last-Modified")


def main() -> int:
    now = datetime.now(timezone.utc)
    elev = sun_elevation(now, LAT, LON)
    if elev < SUN_MIN_ELEVATION and not FORCE:
        print(f"Night (sun at {elev:.1f} deg) - skipping.")
        return 0

    state = load_json(DATA_DIR / "state.json", {})
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    new_lines, failures = [], 0

    for cam, url in CAMERAS.items():
        try:
            body, last_mod = fetch(url)
        except Exception as e:  # keep going with the other camera
            print(f"{cam}: download failed: {e}")
            failures += 1
            continue
        if len(body) < 1000 or not body.startswith(b"\xff\xd8"):
            print(f"{cam}: response is not a JPEG ({len(body)} bytes) - skipping.")
            failures += 1
            continue
        digest = hashlib.sha256(body).hexdigest()
        if state.get(cam, {}).get("sha256") == digest:
            print(f"{cam}: unchanged.")
            continue

        ts = now
        if last_mod:
            try:
                ts = parsedate_to_datetime(last_mod).astimezone(timezone.utc)
            except (TypeError, ValueError):
                pass
        local = ts.astimezone(LOCAL_TZ)
        day = local.strftime("%Y-%m-%d")
        tag = f"frames-{day}"
        fname = f"{cam}_{ts.strftime('%Y%m%dT%H%M%SZ')}.jpg"
        (OUT_DIR / fname).write_bytes(body)

        day_path = DATA_DIR / "days" / f"{day}.json"
        frames = load_json(day_path, [])
        if not any(f["file"] == fname for f in frames):
            frames.append({
                "cam": cam,
                "t": ts.isoformat().replace("+00:00", "Z"),
                "file": fname,
                "url": f"https://github.com/{REPO}/releases/download/{tag}/{fname}",
                "bytes": len(body),
            })
            frames.sort(key=lambda f: f["t"])
            save_json(day_path, frames)

        days = load_json(DATA_DIR / "days.json", [])
        if day not in days:
            days.append(day)
            days.sort()
            save_json(DATA_DIR / "days.json", days)

        state[cam] = {"sha256": digest, "t": ts.isoformat()}
        new_lines.append(f"{tag} {fname}")
        print(f"{cam}: new frame {fname} ({len(body)} bytes)")

    save_json(DATA_DIR / "state.json", state)
    (OUT_DIR / "new.txt").write_text("".join(l + "\n" for l in new_lines))
    return 1 if failures == len(CAMERAS) else 0


if __name__ == "__main__":
    sys.exit(main())
