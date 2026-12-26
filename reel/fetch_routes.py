#!/usr/bin/env python3
"""Fetch the GPS routes of all running activities in one year from Garmin.

Routes can reveal a home address and this repo is public, so the output is
encrypted to the certificate in reel/routes_cert.pem and nothing but counts, HTTP codes and
key names is ever printed.
"""
import json, os, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from fetch_health import Api  # noqa: E402

YEAR = int(os.environ.get("REEL_YEAR", "2026"))
PAGE = 100
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "routes.enc")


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


def fetch_route(api, activity_id):
    """[[lat, lon], ...] or [] when the activity has no usable GPS data."""
    d = api.get(f"/activity-service/activity/{activity_id}/details",
                {"maxChartSize": 100, "maxPolylineSize": 4000})
    points = ((d or {}).get("geoPolylineDTO") or {}).get("polyline") or []
    return [[p["lat"], p["lon"]] for p in points
            if p.get("lat") is not None and p.get("lon") is not None]


def encrypt(data):
    subprocess.run(["openssl", "cms", "-encrypt", "-binary", "-aes256", "-outform", "DER",
                    "-out", OUT, os.path.join(HERE, "routes_cert.pem")],
                   input=json.dumps(data, separators=(",", ":")).encode(), check=True)


def main():
    key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if not key:
        sys.exit("GARMIN_PERSONAL_API_KEY is not set")
    api = Api(key)
    out = []
    for a in fetch_runs(api):
        out.append({"id": a["activityId"], "start": a["startTimeLocal"],
                    "type": a["activityType"]["typeKey"],
                    "distance": a.get("distance") or 0,
                    "moving": a.get("movingDuration") or a.get("duration") or 0,
                    "gain": a.get("elevationGain") or 0,
                    "has_gps": bool(a.get("hasPolyline")),
                    "route": fetch_route(api, a["activityId"])})
        time.sleep(0.5)
    encrypt(out)
    print(f"{len(out)} runs, {sum(r['has_gps'] for r in out)} flagged with GPS, "
          f"{sum(len(r['route']) > 1 for r in out)} routes")


if __name__ == "__main__":
    main()
