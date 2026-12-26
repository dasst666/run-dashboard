import io, os, sys, zipfile
sys.path.insert(0, "scripts")
from fetch_health import Api
from fetch_routes import fetch_runs
import json
api = Api(os.environ["GARMIN_PERSONAL_API_KEY"].strip())
runs = fetch_runs(api)
i = runs[-1]["activityId"]
print("list keys", sorted(runs[-1])[:200])
for p in [f"/activity-service/activity/{i}", f"/activity-service/activity/{i}/details", f"/activity-service/activity/{i}/polyline",
          f"/activity-service/activity/{i}/splits", f"/activity-service/activity/{i}/laps", f"/download-service/files/activity/{i}",
          f"/download-service/export/gpx/activity/{i}", f"/download-service/export/tcx/activity/{i}", f"/download-service/export/fit/activity/{i}",
          f"/activitylist-service/activities/{i}", "/v3/api-docs", "/personalapitoken-service/personal-api/openapi"]:
    code, raw = api._call("https://personal.connectapi.garmin.com" + p, dict(api.h, Accept="*/*"))
    info = "zip" if raw[:2] == b"PK" else "fit" if raw[8:12] == b".FIT" else "xml" if raw[:5] == b"<?xml" else ""
    try: d = json.loads(raw); info = f"json {sorted(d)[:60] if isinstance(d, dict) else type(d).__name__}"
    except Exception: pass
    print(code, p.replace(str(i), "ID"), len(raw), info)
