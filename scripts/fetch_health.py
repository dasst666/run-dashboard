#!/usr/bin/env python3
"""Fetch daily health data (steps, sleep, HRV, resting HR, stress, Body Battery,
respiration, SpO2, VO2max) from the Garmin Connect Personal API.

Output (site/data/):
  * health.enc.json  — AES-256-GCM encrypted with DASHBOARD_PASSWORD (default)
  * health.json      — plain JSON, only when HEALTH_PUBLIC=true and no password

The first run backfills BACKFILL_DAYS; later runs refresh the last REFRESH_DAYS
and merge into the existing file. Nothing but key names is ever printed, because
Action logs of a public repo are public.
"""
import base64, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone

BASE = os.environ.get("GARMIN_API_BASE_URL", "https://personal.connectapi.garmin.com")
DATA = os.path.join(os.path.dirname(__file__), "..", "site", "data")
ENC_PATH, PLAIN_PATH = os.path.join(DATA, "health.enc.json"), os.path.join(DATA, "health.json")
BACKFILL_DAYS, REFRESH_DAYS, DETAIL_DAYS, SCHEMA = 365, 14, 120, 3
ITER = 200_000


# ---------------------------------------------------------------- http
class Api:
    def __init__(self, key):
        self.h = {"Accept": "application/json", "Authorization": "Bearer " + self._token(key)}

    @staticmethod
    def _call(url, headers, method="GET"):
        r = urllib.request.Request(url, method=method, headers=headers)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(r, timeout=60) as resp:
                    return resp.status, resp.read()
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    ra = e.headers.get("Retry-After")
                    time.sleep(min(90, int(ra)) if ra and ra.isdigit() else 20 * (attempt + 1)); continue
                if e.code in (500, 502, 503, 504) and attempt < 3:
                    time.sleep(5 * (attempt + 1)); continue
                return e.code, b""
            except urllib.error.URLError:
                if attempt < 3: time.sleep(5); continue
                raise

    def _token(self, key):
        code, raw = self._call(BASE + "/personalapitoken-service/personal-api/personal-api-key/token",
                               {"Accept": "*/*", "Authorization": "ApiKey " + key}, "POST")
        if code != 200: sys.exit(f"token exchange failed: HTTP {code}")
        t = raw.decode().strip().strip('"')
        if t.startswith("{"):
            d = json.loads(t); t = d.get("token") or d.get("access_token") or d.get("accessToken")
        return t

    def get(self, path, params=None):
        url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
        code, raw = self._call(url, self.h)
        if code != 200:
            print(f"  ! HTTP {code} {path.split('?')[0]}")
            return None
        try: return json.loads(raw) if raw else None
        except ValueError: return None


def chunks(start, end, size):
    s = start
    while s <= end:
        e = min(end, s + timedelta(days=size - 1)); yield s, e; s = e + timedelta(days=1)


def dig(d, path):
    for k in path.split("."):
        if not isinstance(d, dict): return None
        d = d.get(k)
    return d


def as_list(p, *keys):
    if isinstance(p, list): return p
    if isinstance(p, dict):
        for k in keys:
            if isinstance(p.get(k), list): return p[k]
    return []


def shape(name, sample):
    """Log the structure (key names only, never values) of the first record."""
    if isinstance(sample, dict):
        print(f"  {name} keys: {sorted(sample.keys())[:60]}")


def clean(d):
    return {k: v for k, v in d.items() if v is not None and v != [] and v != {}}


# ---------------------------------------------------------------- fetchers
def fetch_all(api, start, end, detail_days):
    days = {}
    def put(day, **vals):
        if day: days.setdefault(day[:10], {}).update(clean(vals))

    print("daily summaries v2")
    first = True
    for s, e in chunks(start, end, 31):
        payload = api.get("/usersummary-service/v2/dailysummaries", {"startDate": s, "endDate": e})
        if first and payload is not None:
            print(f"  v2 payload type={type(payload).__name__} keys={sorted(payload.keys())[:30] if isinstance(payload, dict) else len(payload)}")
        rows = as_list(payload, "dailySummaries", "summaries", "dailySummaryList", "values", "data")
        if isinstance(payload, dict) and not rows and payload.get("calendarDate"): rows = [payload]
        for d in rows:
            if first: shape("v2", d); first = False
            bb_min, bb_max = dig(d, "bodyBattery.minValue"), dig(d, "bodyBattery.maxValue")
            put(d.get("calendarDate"),
                steps=dig(d, "movement.steps.value"), step_goal=dig(d, "movement.steps.goal"),
                dist=dig(d, "movement.steps.distanceInMeters"), floors=dig(d, "movement.floorsAscended.value"),
                cal=dig(d, "calories.burnedTotal"), cal_active=dig(d, "calories.burnedActive"),
                rhr=dig(d, "heartRate.restingValue"), hr_min=dig(d, "heartRate.minValue"), hr_max=dig(d, "heartRate.maxValue"),
                im_mod=dig(d, "intensityMinutes.moderate"), im_vig=dig(d, "intensityMinutes.vigorous"),
                im_goal=dig(d, "intensityMinutes.goal"),
                stress=dig(d, "stress.avgLevel"), stress_max=dig(d, "stress.maxLevel"),
                bb_min=bb_min, bb_max=bb_max, bb_charged=dig(d, "bodyBattery.chargedValue"),
                bb_drained=dig(d, "bodyBattery.drainedValue"), bb_latest=dig(d, "bodyBattery.latestValue"),
                resp=dig(d, "respiration.avgValue"), spo2=dig(d, "pulseOx.avgValue"))

    print("sleep")
    first = True
    for s, e in chunks(start, end, 31):
        for d in as_list(api.get("/sleep-service/sleep/dailySleepSummariesByDate", {"startDate": s, "endDate": e}), "dailySleepSummaries", "sleepSummaries"):
            d = d.get("dailySleepDTO", d) if isinstance(d, dict) else {}
            if first: shape("sleep", d); first = False
            if not d.get("sleepTimeSeconds"): continue
            sc = d.get("sleepScores") or {}
            sub = {k: (v.get("qualifierKey") if isinstance(v, dict) else None) for k, v in sc.items() if k != "overall"}
            need = d.get("sleepNeed") or d.get("nextSleepNeed") or {}
            put(d.get("calendarDate"),
                sl=d.get("sleepTimeSeconds"), sl_deep=d.get("deepSleepSeconds"), sl_light=d.get("lightSleepSeconds"),
                sl_rem=d.get("remSleepSeconds"), sl_awake=d.get("awakeSleepSeconds"), sl_nap=d.get("napTimeSeconds"),
                sl_start=d.get("sleepStartTimestampLocal"), sl_end=d.get("sleepEndTimestampLocal"),
                sl_score=dig(sc, "overall.value"), sl_q=dig(sc, "overall.qualifierKey"),
                sl_hr=d.get("avgHeartRate"), sl_resp=d.get("averageRespirationValue"),
                sl_stress=d.get("avgSleepStress"), sl_awakes=d.get("awakeCount"),
                sl_fb=d.get("sleepScoreFeedback"), sl_insight=d.get("sleepScoreInsight"),
                sl_sub=clean(sub) or None,
                sl_need=need.get("actual") if isinstance(need, dict) else None,
                sl_spo2=d.get("averageSpO2Value"))

    print("hrv")
    first = True
    for s, e in chunks(start, end, 180):
        for d in as_list(api.get(f"/hrv-service/hrv/daily/{s}/{e}"), "hrvSummaries"):
            if first: shape("hrv", d); first = False
            put(d.get("calendarDate"), hrv=d.get("lastNightAvg"), hrv_5=d.get("lastNight5MinHigh"),
                hrv_week=d.get("weeklyAvg"), hrv_status=d.get("status"),
                hrv_lo=dig(d, "baseline.balancedLow"), hrv_hi=dig(d, "baseline.balancedUpper"))

    print("body battery")
    first = True
    for s, e in chunks(start, end, 31):
        for d in as_list(api.get("/wellness-service/wellness/bodyBattery/reports/daily", {"startDate": s, "endDate": e})):
            if first: shape("bb", d); first = False
            arr = [v for v in as_list(d.get("bodyBatteryValuesArray")) if isinstance(v, list) and len(v) > 1 and v[1] is not None]
            put(d.get("date") or d.get("calendarDate"),
                bb_hi=max((v[1] for v in arr), default=None), bb_lo=min((v[1] for v in arr), default=None),
                bb_eod=dig(d, "endOfDayBodyBatteryDynamicFeedbackEvent.bodyBatteryLevel"),
                bb_fb=dig(d, "endOfDayBodyBatteryDynamicFeedbackEvent.feedbackShortType"))

    print("stress")
    first = True
    for s, e in chunks(start, end, 28):
        for d in as_list(api.get(f"/usersummary-service/stats/stress/daily/{s}/{e}")):
            if first: shape("stress", d); first = False
            v = d.get("values") or {}
            put(d.get("calendarDate"), st_rest=v.get("restStressDuration"), st_low=v.get("lowStressDuration"),
                st_med=v.get("mediumStressDuration"), st_high=v.get("highStressDuration"))

    print("vo2max")
    for s, e in chunks(start, end, 366):
        for d in as_list(api.get(f"/metrics-service/metrics/maxmet/daily/{s}/{e}")):
            g = d.get("generic") or {}
            put(g.get("calendarDate"), vo2=g.get("vo2MaxPreciseValue") or g.get("vo2MaxValue"))

    print(f"per-day detail for last {detail_days} days (sleep score, resting HR, steps)")
    shown = set()
    for i in range(detail_days):
        day = (end - timedelta(days=i)).isoformat()
        time.sleep(0.4)
        sp = api.get("/sleep-service/sleep/dailySleep", {"date": day})
        if isinstance(sp, dict):
            dto = sp.get("dailySleepDTO") or sp
            if "sleep" not in shown and sp:
                shown.add("sleep"); print(f"  dailySleep top keys: {sorted(sp.keys())[:40]}"); print(f"  dailySleepDTO keys: {sorted(dto.keys())[:80]}")
            sc = dto.get("sleepScores") or {}
            need = dto.get("sleepNeed") or {}
            sub = {k: (v.get("qualifierKey") if isinstance(v, dict) else None) for k, v in sc.items() if k not in ("overall", "totalDuration")}
            put(day, sl_score=dig(sc, "overall.value"), sl_q=dig(sc, "overall.qualifierKey"),
                sl_hr=dto.get("avgHeartRate"), sl_resp=dto.get("averageRespirationValue"),
                sl_stress=dto.get("avgSleepStress"), sl_awakes=dto.get("awakeCount"),
                sl_fb=dto.get("sleepScoreFeedback"), sl_insight=dto.get("sleepScoreInsight"),
                sl_sub=clean(sub) or None, sl_need=need.get("actual") if isinstance(need, dict) else (need if isinstance(need, (int, float)) else None),
                sl_spo2=dto.get("averageSpO2Value"),
                sl_hrv=sp.get("avgOvernightHrv"), sl_rhr=sp.get("restingHeartRate"),
                bb_sleep_change=sp.get("bodyBatteryChange"))
            if dto.get("sleepTimeSeconds"):
                put(day, sl=dto.get("sleepTimeSeconds"), sl_deep=dto.get("deepSleepSeconds"), sl_light=dto.get("lightSleepSeconds"),
                    sl_rem=dto.get("remSleepSeconds"), sl_awake=dto.get("awakeSleepSeconds"),
                    sl_start=dto.get("sleepStartTimestampLocal"), sl_end=dto.get("sleepEndTimestampLocal"))
        time.sleep(0.4)
        us = api.get("/usersummary-service/usersummary/daily", {"calendarDate": day})
        if i < 2:
            nn = lambda o: sorted(k for k, v in o.items() if v not in (None, [], {}, 0)) if isinstance(o, dict) else type(o).__name__
            print(f"  [{day}] dailySleep non-empty: {nn(sp)}"[:600])
            print(f"  [{day}] dailySleepDTO non-empty: {nn((sp or {}).get('dailySleepDTO') if isinstance(sp, dict) else None)}"[:600])
            print(f"  [{day}] lastSync={(us or {}).get('lastSyncTimestampGMT') if isinstance(us, dict) else None}")
        if isinstance(us, dict) and us:
            if "us" not in shown: shown.add("us"); print(f"  usersummary keys: {sorted(us.keys())[:90]}")
            put(day, steps=us.get("totalSteps"), step_goal=us.get("dailyStepGoal"), dist=us.get("totalDistanceMeters"),
                floors=us.get("floorsAscended"), cal=us.get("totalKilocalories"), cal_active=us.get("activeKilocalories"),
                rhr=us.get("restingHeartRate"), hr_min=us.get("minHeartRate"), hr_max=us.get("maxHeartRate"),
                im_mod=us.get("moderateIntensityMinutes"), im_vig=us.get("vigorousIntensityMinutes"), im_goal=us.get("intensityMinutesGoal"),
                stress=us.get("averageStressLevel") if (us.get("averageStressLevel") or -1) >= 0 else None,
                stress_max=us.get("maxStressLevel") if (us.get("maxStressLevel") or -1) >= 0 else None,
                bb_charged=us.get("bodyBatteryChargedValue"), bb_drained=us.get("bodyBatteryDrainedValue"),
                bb_max=us.get("bodyBatteryHighestValue"), bb_min=us.get("bodyBatteryLowestValue"),
                bb_latest=us.get("bodyBatteryMostRecentValue"), bb_wake=us.get("bodyBatteryAtWakeTime"),
                spo2=us.get("averageSpo2"), resp=us.get("avgWakingRespirationValue"),
                sedentary=us.get("sedentarySeconds"), active_s=us.get("activeSeconds"))

    print("steps (range)")
    for s, e in chunks(start, end, 28):
        for d in as_list(api.get(f"/usersummary-service/stats/steps/daily/{s}/{e}")):
            day = d.get("calendarDate")
            if day and not (days.get(day) or {}).get("steps"):
                put(day, steps=d.get("totalSteps"), step_goal=d.get("stepGoal"), dist=d.get("totalDistance"))

    print("training load (all activities)")
    page_start = 0
    since = start.isoformat()
    while True:
        page = as_list(api.get("/activitylist-service/activities/search/activities",
                               {"start": page_start, "limit": 100, "startDate": since, "endDate": end.isoformat()}),
                       "activityList", "activities")
        for a in page:
            day = (a.get("startTimeLocal") or "")[:10]
            if not day: continue
            x = days.setdefault(day, {})
            x["load"] = round(x.get("load", 0) + (a.get("activityTrainingLoad") or 0), 1)
            x["act_min"] = round(x.get("act_min", 0) + (a.get("duration") or 0) / 60)
            acts = x.setdefault("acts", [])
            acts.append(clean({"t": (a.get("activityType") or {}).get("typeKey"), "n": a.get("activityName"),
                               "s": a.get("startTimeLocal", "")[11:16], "d": round(a.get("duration") or 0),
                               "km": round((a.get("distance") or 0) / 1000, 2) or None,
                               "load": a.get("activityTrainingLoad"), "hr": a.get("averageHR")}))
        if len(page) < 100: break
        page_start += 100
    return days


# ---------------------------------------------------------------- crypto
def _key(password, salt):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITER).derive(password.encode())


def encrypt(obj, password):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(password, salt)).encrypt(iv, json.dumps(obj, separators=(",", ":")).encode(), None)
    b = lambda x: base64.b64encode(x).decode()
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": ITER, "salt": b(salt), "iv": b(iv), "ct": b(ct)}


def decrypt(env, password):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    d = lambda k: base64.b64decode(env[k])
    return json.loads(AESGCM(_key(password, d("salt"))).decrypt(d("iv"), d("ct"), None))


# ---------------------------------------------------------------- main
def main():
    key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    password = os.environ.get("DASHBOARD_PASSWORD", "")
    public = os.environ.get("HEALTH_PUBLIC", "").lower() == "true"
    if not key: sys.exit("GARMIN_PERSONAL_API_KEY is not set")
    if not password and not public:
        print("DASHBOARD_PASSWORD is not set and HEALTH_PUBLIC is not true: skipping health data (nothing is published).")
        return

    old, old_schema = {}, 0
    try:
        if password and os.path.exists(ENC_PATH):
            prev = decrypt(json.load(open(ENC_PATH)), password); old, old_schema = prev.get("days", {}), prev.get("schema", 1)
        elif not password and os.path.exists(PLAIN_PATH):
            prev = json.load(open(PLAIN_PATH)); old, old_schema = prev.get("days", {}), prev.get("schema", 1)
    except Exception as e:  # wrong/rotated password -> rebuild from scratch
        print("existing health file unreadable, rebuilding:", type(e).__name__)
        old = {}

    end = date.today()
    backfill = len(old) <= 30 or old_schema < SCHEMA
    start = end - timedelta(days=(BACKFILL_DAYS if backfill else REFRESH_DAYS) - 1)
    print(f"fetching {start} .. {end} ({'backfill' if backfill else 'refresh'})")
    new = fetch_all(Api(key), start, end, DETAIL_DAYS if backfill else REFRESH_DAYS)

    days = {k: dict(v) for k, v in old.items()}
    for k, v in new.items():
        days.setdefault(k, {}).update(v)
    out = {"schema": SCHEMA, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "days": dict(sorted(days.items()))}
    cov = {}
    for v in days.values():
        for f in v: cov[f] = cov.get(f, 0) + 1
    print("days with each field:", dict(sorted(cov.items())))
    for k in sorted(days)[-3:]:
        print(f"  {k}: {len(days[k])} fields, has sleep={'sl' in days[k]} steps={'steps' in days[k]} rhr={'rhr' in days[k]} hrv={'hrv' in days[k]}")
    os.makedirs(DATA, exist_ok=True)
    if password:
        json.dump(encrypt(out, password), open(ENC_PATH, "w"))
        if os.path.exists(PLAIN_PATH): os.remove(PLAIN_PATH)
        print(f"saved {len(days)} days -> health.enc.json (encrypted)")
    else:
        json.dump(out, open(PLAIN_PATH, "w"), ensure_ascii=False, separators=(",", ":"))
        print(f"saved {len(days)} days -> health.json (public)")


if __name__ == "__main__":
    main()
