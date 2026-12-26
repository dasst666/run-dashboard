#!/usr/bin/env python3
"""Fetch the route shapes of all running activities in one year from Garmin.

The Personal API has no polyline endpoint, so routes are read from the original
FIT files. Routes can reveal a home address and this repo is public, therefore:
  * coordinates are turned into metres around the centre of each route, so the
    output has shapes but no locations;
  * the output is encrypted to the certificate in reel/routes_cert.pem;
  * only counts, HTTP codes and the ciphertext are ever printed.
"""
import base64, gzip, io, json, math, os, subprocess, sys, time, zipfile

import fitdecode

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
from fetch_health import BASE, Api  # noqa: E402

YEAR = int(os.environ.get("REEL_YEAR", "2026"))
PAGE = 100
MAX_POINTS = 4000
SEMICIRCLE = 180 / 2 ** 31


def fetch_runs(api):
    runs, start = {}, 0
    while True:
        page = api.get("/activitylist-service/activities/search/activities",
                       {"start": start, "limit": PAGE,
                        "startDate": f"{YEAR}-01-01", "endDate": f"{YEAR}-12-31"})
        if isinstance(page, dict):
            page = page.get("activityList") or page.get("activities")
        if page is None:
            sys.exit("activity list request failed")
        for a in page:
            kind = (a.get("activityType") or {}).get("typeKey", "")
            if "run" in kind and str(a.get("startTimeLocal", "")).startswith(str(YEAR)):
                runs[a["activityId"]] = a
        if not page:
            break
        start += len(page)
    return sorted(runs.values(), key=lambda a: a["startTimeLocal"])


def fit_points(raw):
    points = []
    with fitdecode.FitReader(io.BytesIO(raw)) as fit:
        for frame in fit:
            if isinstance(frame, fitdecode.FitDataMessage) and frame.name == "record":
                lat = frame.get_value("position_lat", fallback=None)
                lon = frame.get_value("position_long", fallback=None)
                if lat is not None and lon is not None:
                    points.append((lat * SEMICIRCLE, lon * SEMICIRCLE))
    return points


def to_shape(points):
    """Metres east/north of the route's own centre, thinned to MAX_POINTS."""
    if len(points) < 2:
        return []
    lats, lons = zip(*points)
    lat0, lon0 = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
    k = 111_320
    xy = [((lon - lon0) * k * math.cos(math.radians(lat0)), (lat - lat0) * k) for lat, lon in points]
    step = max(1, len(xy) / MAX_POINTS)
    idx = sorted({int(i * step) for i in range(int(len(xy) / step))} | {len(xy) - 1})
    return [[round(xy[i][0], 1), round(xy[i][1], 1)] for i in idx]


def fetch_shape(api, activity_id):
    """None when the file could not be fetched, [] when it holds no GPS."""
    code, raw = api._call(f"{BASE}/download-service/files/activity/{activity_id}",
                          dict(api.h, Accept="*/*"))
    if code != 200:
        print(f"  ! HTTP {code} on an activity file")
        return None
    points = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for name in z.namelist():
            if name.lower().endswith(".fit"):
                points += fit_points(z.read(name))
    return to_shape(points)


def encrypt(data):
    raw = gzip.compress(json.dumps(data, separators=(",", ":")).encode())
    return subprocess.run(["openssl", "cms", "-encrypt", "-binary", "-aes256", "-outform", "DER",
                           os.path.join(HERE, "routes_cert.pem")],
                          input=raw, stdout=subprocess.PIPE, check=True).stdout


def main():
    key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if not key:
        sys.exit("GARMIN_PERSONAL_API_KEY is not set")
    api = Api(key)
    out = []
    for a in fetch_runs(api):
        out.append({"id": a["activityId"], "name": a.get("activityName"),
                    "start": a["startTimeLocal"], "type": a["activityType"]["typeKey"],
                    "distance": a.get("distance") or 0,
                    "moving": a.get("movingDuration") or a.get("duration") or 0,
                    "duration": a.get("duration") or 0,
                    "gain": a.get("elevationGain") or 0,
                    "route": fetch_shape(api, a["activityId"])})
        time.sleep(0.5)
    print(f"{len(out)} runs, {sum(bool(r['route']) for r in out)} routes, "
          f"{sum(r['route'] is None for r in out)} files failed")
    text = base64.b64encode(encrypt(out)).decode()
    for i in range(0, len(text), 4000):
        print("ENC:" + text[i:i + 4000])


if __name__ == "__main__":
    main()
