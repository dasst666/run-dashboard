#!/usr/bin/env python3
"""Fetch all running activities from the Garmin Connect Personal API.

Auth: GARMIN_PERSONAL_API_KEY (GCDC_...) is exchanged for a short-lived bearer
token. Only summary fields are kept (no GPS / polylines).
Writes site/data/runs.json (summary fields only, no GPS).
"""
import json, os, sys, time, urllib.request, urllib.error, urllib.parse
from datetime import datetime, timezone

BASE = os.environ.get("GARMIN_API_BASE_URL", "https://personal.connectapi.garmin.com")
OUT = os.path.join(os.path.dirname(__file__), "..", "site", "data", "runs.json")
PAGE = 100

def req(method, path, headers, params=None):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    r = urllib.request.Request(url, method=method, headers=headers)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            body = e.read()[:300].decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(5 * (attempt + 1)); continue
            sys.exit(f"HTTP {e.code} on {path}: {body}")

def token(key):
    raw = req("POST", "/personalapitoken-service/personal-api/personal-api-key/token",
              {"Accept": "*/*", "Authorization": f"ApiKey {key}"})
    t = raw.decode().strip().strip('"')
    if t.startswith("{"):
        d = json.loads(t); t = d.get("token") or d.get("access_token") or d.get("accessToken")
    return t

def is_run(a):
    t = (a.get("activityType") or {}).get("typeKey", "")
    return "run" in t  # running, trail_running, treadmill_running, track_running, indoor_running, virtual_run...

KEEP = ["activityId", "activityName", "startTimeLocal", "startTimeGMT", "distance", "duration",
        "movingDuration", "elapsedDuration", "averageSpeed", "maxSpeed", "averageHR", "maxHR",
        "elevationGain", "elevationLoss", "calories", "averageRunningCadenceInStepsPerMinute",
        "steps", "vO2MaxValue", "aerobicTrainingEffect", "anaerobicTrainingEffect",
        "trainingEffectLabel", "activityTrainingLoad", "avgStrideLength", "fastestSplit_1000",
        "fastestSplit_1609", "fastestSplit_5000", "fastestSplit_10000", "fastestSplit_21098",
        "fastestSplit_42195", "hrTimeInZone_1", "hrTimeInZone_2", "hrTimeInZone_3",
        "hrTimeInZone_4", "hrTimeInZone_5"]

def slim(a):
    d = {k: a.get(k) for k in KEEP if a.get(k) is not None}
    d["type"] = (a.get("activityType") or {}).get("typeKey")
    return d

def main():
    key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if not key:
        sys.exit("GARMIN_PERSONAL_API_KEY is not set")
    tok = token(key)
    h = {"Accept": "application/json", "Authorization": f"Bearer {tok}"}
    runs, start = [], 0
    while True:
        page = json.loads(req("GET", "/activitylist-service/activities/search/activities", h,
                              {"start": start, "limit": PAGE}))
        if isinstance(page, dict):
            page = page.get("activityList") or page.get("activities") or []
        if not page:
            break
        runs += [slim(a) for a in page if is_run(a)]
        print(f"page start={start}: {len(page)} activities, runs so far {len(runs)}")
        if len(page) < PAGE:
            break
        start += PAGE
    runs.sort(key=lambda r: r.get("startTimeLocal", ""))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump({"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "runs": runs}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"saved {len(runs)} runs -> {OUT}")

if __name__ == "__main__":
    main()
