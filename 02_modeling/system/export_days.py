"""Step 7a: write one JSON file per morning for the UI (and later for Contextual).

app/data/days.json            list of dates with counts and the highest level per plant
app/data/days/<date>.json     everything the morning screen needs for that date:
  plants   status, report coverage, every sensor's 24 hourly values vs expected band, tomorrow's forecast (P50 and
           P10-P90 band issued at the end of that day, forecast.py)
  alerts   one record per alert (team "exception" fields + level, evidence with numbers, what to check)
  slow     slow-fault episodes active that day; sensor_faults notices; review draft (numbers from the alerts only)
  ammonia  the detector list with calibration dates (09-30 snapshot) and that day's detector readings
Every alert and slow fault also carries "floor" for the floor console (app/index.html): a plain title, the room, an icon
and one line of numbers ("{0}, normally {1}" with the numbers in "nums", each [value, unit, role]); every sensor carries
the 72-hour forecast issued at the end of the day ("forecast_72": fc, lo, hi, hours 0-71 of the next three days).
Response times and owners are placeholders until the client confirms them (see MODEL_CARD limits).
"""
import json
import re

import numpy as np
import pandas as pd

import config as cfg
from detect import judged_state, role

APP = cfg.OUT.parent / "app" / "data"
(APP / "days").mkdir(parents=True, exist_ok=True)
RANK = {"Watch": 1, "Attention": 2, "Critical": 3}
NOTIFY = ("new", "getting worse")   # statuses that notify someone (see score.py)
OWNER = {"receiver": "refrigeration_tech", "comp_trip": "refrigeration_tech", "food_safety": "shift_supervisor",
         "plant_event": "refrigeration_tech", "sudden": "refrigeration_tech", "peak_rising": "refrigeration_tech",
         "peak_trend": "refrigeration_tech", "drift": "maintenance_lead"}
RESPOND = {"Critical": "Page on-call now (client to confirm)", "Attention": "Within the shift (client to confirm)",
           "Watch": "At the next daily review (client to confirm)"}
CHECK = {
    "receiver": "Check the receiver level and sight glass, the high-pressure side and the condenser. Coolers warm while the receiver is empty.",
    "comp_trip": "Find which compressor stopped and why (alarm, oil, power). Confirm a backup compressor is carrying the load.",
    "food_safety": "Check the room on site: door, evaporator, product temperatures. Product above 41°F needs a hold decision.",
    "plant_event": "Several sensors moved together: look for one shared cause first (receiver, compressor, power).",
    "cold_room": "Check the door, the evaporator and the last defrost.", "freezer": "Check the door, defrost and evaporator fans.",
    "engine": "Check the ventilation fans, louvers and doors.", "system": "Check vessel levels, pressures and which compressors run.",
    "room_other": "Check the room on the next round.",
    "peak_rising": "The same-time spike is bigger than usual: check what runs at that time (defrost, thermostat, door).",
    "peak_trend": "The same-time spike grows day by day: plan a check before it reaches 41°F.",
    "drift": "Slow change from normal: inspect on the next maintenance round.",
}
LEVEL_TITLE = {"receiver": "Receiver near empty during production", "comp_trip": "Compressor stopped with no backup",
               "food_safety": "Cold room above 41°F", "plant_event": "Several sensors off normal at once",
               "sudden": "Reading far from normal", "peak_rising": "Recurring spike bigger than normal",
               "peak_trend": "Recurring spike growing", "drift": "Slow drift from normal"}


def plain(s):
    """Plain-language slow-fault description from the stored numbers."""
    import re
    nums = [float(x) for x in re.findall(r"[-+]?\d+\.?\d*", str(s.detail))]
    if s.rule == "peak_rising" and len(nums) >= 2:
        return f"Nightly peak {nums[0]:.1f}°F, well above its usual {nums[1]:.1f}°F"
    if s.rule == "peak_trend" and len(nums) >= 2:
        return f"Nightly peak rising about {nums[0]:.1f}°F a day, now {nums[1]:.1f}°F"
    if s.rule == "drift" and nums:
        return f"Daily level running {'above' if nums[0] > 0 else 'below'} its April-May normal (z {nums[0]:+.1f})"
    return str(s.detail)


def r1(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), 1) + 0.0   # no "-0.0"


# Floor console wording. Titles say what is wrong in a few words; the numbers go in "nums" so the console can show and
# check each one. Units: degF, degF_delta (a difference), pct_level, pct_FLA, pct_open, psig, psid, ppm, min, date, "".
SUBJECT = {"cold_room": "Cold room", "freezer": "Freezer", "engine": "Engine room", "room_other": "Room", "compressor": "Compressor"}
DIRECTION = {"degF": ("warmer", "colder"), "psig": ("higher", "lower"), "psid": ("higher", "lower"), "pct_level": ("higher", "lower"),
             "pct_FLA": ("higher", "lower"), "pct_open": ("more open", "less open")}
UNIT_SUBJECT = {"psig": "Pressure", "psid": "Pressure", "pct_level": "Vessel level", "pct_FLA": "Compressor load", "pct_open": "Valve"}
COMP_TITLE = {"motor_load": "Compressor working harder than normal", "oil_pump_pres": "Compressor oil pressure low",
              "filter_diff_pres": "Compressor oil filter clogging", "oil_temp": "Compressor oil running hot",
              "oil_sep_temp": "Oil separator running hot"}
COMP_UNIT = {"motor_load": "pct_FLA", "oil_pump_pres": "psig", "filter_diff_pres": "psid", "oil_temp": "degF_delta", "oil_sep_temp": "degF_delta"}
FLOOR_TITLE = {"food_safety": "Cold room above 41°F", "receiver": "Receiver nearly empty", "comp_trip": "Compressor stopped, no backup",
               "plant_event": "Several readings off at once", "dock_door_open_long": "Dock door left open",
               "dock_door_repeated": "Dock door keeps being left open", "receipt_temp_out_of_spec": "Delivery arrived too warm",
               "setpoint_offset": "Room warmer than its setpoint", "A1_idlh": "Ammonia at a dangerous level",
               "A2_alarm": "Ammonia alarm", "A3_warning": "Ammonia warning", "A4_growing_leak": "Small ammonia readings increasing",
               "A5_possible_loss": "Possible ammonia loss", "A6_calibration_overdue": "Gas detectors overdue for calibration",
               "A7_trip_with_ammonia": "Compressor trip with ammonia", "peak_rising": "Nightly spike bigger than usual",
               "peak_trend": "Nightly spike growing", "drift": "Slowly drifting from normal"}
ICON = {"food_safety": "temp", "sudden": "temp", "plant_event": "temp", "receiver": "gauge", "comp_trip": "gear", "comp_health": "gear",
        "dock_door_open_long": "door", "dock_door_repeated": "door", "receipt_temp_out_of_spec": "truck", "setpoint_offset": "temp",
        "peak_rising": "temp", "peak_trend": "temp", "drift": "temp"}


def floor_sensor(rule, reading, role_):
    """Floor fields for a controller alert from its lead reading (value and normal at the worst hour)."""
    w = reading
    unit = w["unit"]
    if rule == "sudden":
        up, down = DIRECTION.get(unit, ("higher", "lower"))
        subject = SUBJECT.get(role_) if unit == "degF" else UNIT_SUBJECT.get(unit, "Reading")
        title = f"{subject or 'Reading'} {up if (w['value'] or 0) >= (w['expected'] or 0) else down} than normal"
    else:
        title = FLOOR_TITLE[rule]
    icon = "gauge" if unit != "degF" and rule == "sudden" else ICON.get(rule, "temp")
    return {"title": title, "room": w["name"], "icon": icon, "text": "{0}, normally {1}",
            "nums": [[w["value"], unit, "value"], [w["expected"], unit, "normal"]], "sensor": w["sensor"], "at": w["ts"]}


def floor_extra(a, names, places):
    """Floor fields for an ammonia, setpoint, operations or compressor alert, from the rule's own record.
    places: detector id -> location (calibration table)."""
    d, pts, p = str(a.detail), [x for x in str(a.points).split(",") if x and x != "nan"], a.plant_code
    f = {"title": FLOOR_TITLE.get(a.rule, a.title), "room": pts[0] if pts else f"Plant {p}", "icon": ICON.get(a.rule, "gas"), "text": "", "nums": []}
    if a.rule == "dock_door_open_long":
        m = re.match(r"Door (\S+) \((.*?)\) open", d)
        f.update(room=f"Door {m[1]} ({m[2]})" if m else pts[0], text="Open {0}", nums=[[int(round(a.peak_value)), "min", "minutes"]])
    elif a.rule == "dock_door_repeated":
        m = re.match(r"Door (\S+) \((.*?)\) was open more than (\d+) min on (\d+) days in the last (\d+)", d)
        if m: f.update(room=f"Door {m[1]} ({m[2]})", text="Open over {0} on {1} of the last {2} days",
                       nums=[[int(m[3]), "min", "limit"], [int(m[4]), "", "days"], [int(m[5]), "", "window"]])
    elif a.rule == "receipt_temp_out_of_spec":
        rid = [x[8:] for x in pts if x.startswith("receipt_")][-1]
        m = re.search(rf"{rid} [^;]*?(-?\d+\.?\d*)F \(limit (-?\d+\.?\d*)F, [^,]*, door (\S+?),", d)
        carrier = d.split(":")[0]
        if m: f.update(room=f"{carrier}, door {m[3]}", text="Load at {0}, limit {1}",
                       nums=[[float(m[1]), "degF", "value"], [float(m[2]), "degF", "limit"]], receipt=rid)
    elif a.rule == "setpoint_offset":
        m = re.search(r"against its (-?\d+\.?\d*)F setpoint.*?; ([+-]\d+\.?\d*)F on average", d)
        f["room"] = names.loc[(p, pts[0]), "point"] if (p, pts[0]) in names.index else pts[0]
        if m: f.update(text="About {0} above its {1} setpoint", nums=[[abs(float(m[2])), "degF_delta", "above"], [float(m[1]), "degF", "setpoint"]])
    elif a.rule == "comp_health":
        key = re.sub(r"_c0\d$", "", pts[0])
        f.update(title=COMP_TITLE.get(key, a.title), room=f"Compressor {a.title[:4]}", text="{0} above normal for the same load"
                 if a.peak_value >= 0 else "{0} below normal for the same load", nums=[[r1(abs(a.peak_value)), COMP_UNIT.get(key, ""), "offset"]])
    elif a.rule in ("A1_idlh", "A2_alarm", "A3_warning"):
        m = re.match(r"(\S+) \((.*?)\) read (\d+\.?\d*) ppm.*?\(warning (\d+\.?\d*)", d)
        if m: f.update(room=f"{m[1]} ({m[2]})", text="{0}, warning at {1}", nums=[[float(m[3]), "ppm", "value"], [float(m[4]), "ppm", "limit"]])
    elif a.rule == "A4_growing_leak":     # first notice "GD-A-04 (place): 3 detections ..."; re-notice "GD-A-04: 6 detections ..."
        m = re.match(r"([^\s:]+)(?: \((.*?)\))?: (\d+) detections in the last (\d+) days.*?peak (\d+\.?\d*) ppm", d)
        if m: f.update(room=f"{m[1]} ({m[2] or places.get(m[1], '')})".replace(" ()", ""), text="{0} small readings in {1} days, up to {2}",
                       nums=[[int(m[3]), "", "count"], [int(m[4]), "", "window"], [float(m[5]), "ppm", "peak"]])
    elif a.rule == "A5_possible_loss":
        m = re.search(r"receiver level averaged (\d+\.?\d*)% .*?low of (\d+\.?\d*)%", d)
        if m: f.update(room="Receiver", text="Receiver at {0}, below its usual low of {1}",
                       nums=[[float(m[1]), "pct_level", "value"], [float(m[2]), "pct_level", "low"]])
    elif a.rule == "A6_calibration_overdue":
        m = re.search(r"due for calibration on (\d{4}-\d\d-\d\d)", d)
        f.update(room="Gas detectors", text="{0} detectors overdue since {1}", nums=[[len(pts), "", "count"], [m[1] if m else None, "date", "due"]])
    elif a.rule == "A7_trip_with_ammonia":
        f.update(room="Compressors", text="Ammonia up to {0} near the trip", nums=[[r1(a.peak_value), "ppm", "peak"]])
    if not f["text"]: f["text"] = d[:90]
    return f


def floor_slow(s, name, today):
    """Floor fields for a slow fault (drift, nightly peak rising or growing). today: that day's hours of the drift points
    with their April-May normal (fixedw_med, the drift rule's reference) and the judged flag."""
    nums = [float(x) for x in re.findall(r"[-+]?\d+\.?\d*", str(s.detail))]
    f = {"title": FLOOR_TITLE[s.rule], "room": name, "icon": "temp", "text": "", "nums": []}
    if s.rule == "peak_rising" and len(nums) >= 2:
        f.update(text="Nightly peak {0}, normally {1}", nums=[[nums[0], "degF", "value"], [nums[1], "degF", "normal"]])
    elif s.rule == "peak_trend" and len(nums) >= 2:
        f.update(text="Nightly peak up {0} a day, now {1}", nums=[[nums[0], "degF_delta", "rate"], [nums[1], "degF", "now"]])
    elif s.rule == "drift":
        g = today[(today.plant_code == s.plant_code) & (today.point_id == s.point_id)]
        g = g[g.usable.fillna(False) & g.judged & g.fixedw_med.notna()]
        v, e = g.value_clean.mean(), g.fixedw_med.mean()
        unit = g.unit.iloc[0] if len(g) else ""
        if len(g) and not np.isnan(v) and not np.isnan(e):
            f.update(text="Daily average {0}, normally {1}", nums=[[r1(v), unit, "value"], [r1(e), unit, "normal"]])
        else:
            f["text"] = "Drifting from its normal level"
    return f


def main():
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    m["role"] = [role(p, i, u) for p, i, u in zip(m.plant_code, m.point_id, m.unit)]
    names = m.drop_duplicates(["plant_code", "point_id"]).set_index(["plant_code", "point_id"])[["point", "unit", "role"]]
    # The forecast issued at the end of each day for the next 72 hours, with its calibrated P10-P90 band (forecast.py):
    # fc72[day][(plant, point)] = array (3, 72) of fc, lo, hi; hour 0 is midnight of the next day.
    fc = pd.read_pickle(cfg.OUT / "forecast_hourly.pkl")
    fc = fc.assign(issue=fc.D.dt.strftime("%Y-%m-%d"), slot=(fc.k - 1) * 24 + fc.timestamp.dt.hour)
    fc72 = {}
    for (day, p, pid), g in fc.groupby(["issue", "plant_code", "point_id"]):
        arr = np.full((3, 72), np.nan); arr[:, g.slot.to_numpy()] = g[["fc", "lo", "hi"]].to_numpy(float).T
        fc72.setdefault(day, {})[(p, pid)] = arr
    ev = pd.read_csv(cfg.OUT / "alerts_events.csv", parse_dates=["start", "end"])
    raw = pd.read_csv(cfg.OUT / "alerts_raw.csv", parse_dates=["start", "end"])
    slow = pd.read_csv(cfg.OUT / "alerts_slow.csv")
    # Drift points with the drift rule's reference (April-May normal) for the floor line.
    dpts = set(zip(slow[slow.rule == "drift"].plant_code, slow[slow.rule == "drift"].point_id))
    dm = m[[(p, i) in dpts for p, i in zip(m.plant_code, m.point_id)]].reset_index(drop=True)
    dm = dm.merge(pd.read_pickle(cfg.OUT / "expected_hourly.pkl")[["plant_code", "point_id", "timestamp", "fixedw_med"]],
                  on=["plant_code", "point_id", "timestamp"], how="left")
    dm["judged"] = judged_state(dm)
    # Ammonia detectors: the calibration table (09-30 snapshot, as ammonia.py uses it) and the detector readings log.
    cal = pd.read_csv(cfg.OPS / "ammonia_detector_calibration_status_2026-09-30.csv")
    nh3 = pd.read_csv(cfg.OPS / "ammonia_detector_events_2026-04_to_09.csv")
    nh3["date"] = nh3.timestamp.str[:10]
    places = dict(zip(cal.detector_id, cal.location))
    cov = pd.concat([pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_coverage.csv").assign(plant_code=p) for p in cfg.PLANTS])
    hz = m.set_index(["plant_code", "point_id", "timestamp"]).sort_index()   # time-sorted, so window slicing is exact
    extra = pd.concat([pd.read_csv(cfg.OUT / f, parse_dates=["start", "end"]) for f in
                       ["alerts_ammonia.csv", "alerts_setpoint.csv", "alerts_ops.csv", "alerts_compressor.csv"] if (cfg.OUT / f).exists()], ignore_index=True)
    notices = pd.read_csv(cfg.OUT / "data_health_notices.csv") if (cfg.OUT / "data_health_notices.csv").exists() else pd.DataFrame(columns=["plant_code", "date", "detail"])

    def evidence(p, pts, s, e, rule):
        """Worst hour per sensor in the alert window, straight from the hourly table.
        The sensor that triggered the rule comes first (receiver for 'receiver', the warmest cold room for 'food_safety')."""
        out = []
        for pid in [x for x in pts if x and x not in ("plant", "compressors")]:
            try:
                d = hz.loc[(p, pid)].loc[s:e]
            except KeyError:
                continue
            d = d[d.usable & d.z.notna()]
            if d.empty: continue
            t = d.z.abs().idxmax(); r = d.loc[t]
            nm, unit = names.loc[(p, pid), "point"], names.loc[(p, pid), "unit"]
            if rule == "food_safety" and names.loc[(p, pid), "role"] == "cold_room" and d.value_clean.max() > 41:
                t = d.value_clean.idxmax(); r = d.loc[t]
            out.append({"sensor": pid, "name": nm, "unit": unit, "ts": t.strftime("%Y-%m-%d %H:%M"),
                        "time": t.strftime("%H:%M") if t.normalize() == s.normalize() else t.strftime("%b %d %H:%M"), "value": r1(r.value_clean),
                        "expected": r1(r.exp_med), "z": r1(r.z), "hours": int(len(d[d.z.abs() > cfg.Z_CUT])),
                        "hours_above_41": int((d.value_clean > 41).sum()) if names.loc[(p, pid), "role"] == "cold_room" else None})
        def lead(x):
            if rule == "receiver" and x["sensor"] == "hpr_v1_level": return (0, 0)
            if rule == "food_safety" and x["hours_above_41"]: return (0, -x["value"])
            return (1, -abs(x["z"] or 0))
        return sorted(out, key=lead)

    def trip_evidence(t0):
        """Each Plant B compressor one hour before vs at the trip, and when total load came back."""
        before, rows = t0 - pd.Timedelta(hours=1), []
        def load(pid, t):
            try:
                r = hz.loc[("B", pid, t)]
                return float(r.value_clean) if r.usable else None
            except KeyError:
                return None
        ids = [f"motor_load_c0{i}" for i in range(1, 5)]
        b = {i: load(i, before) for i in ids}; n = {i: load(i, t0) for i in ids}
        tot_b, tot_n = sum(v or 0 for v in b.values()), sum(v or 0 for v in n.values())
        back = None
        for h in range(1, 25):
            t = t0 + pd.Timedelta(hours=h)
            if sum(load(i, t) or 0 for i in ids) >= 0.6 * tot_b: back = t; break
        stopped = [i for i in ids if (b[i] or 0) >= 20 and (n[i] or 0) <= 5]
        for i in sorted(ids, key=lambda i: (i not in stopped, i)):
            rows.append({"sensor": i, "name": names.loc[("B", i), "point"], "unit": "pct_FLA", "ts": t0.strftime("%Y-%m-%d %H:%M"),
                         "time": t0.strftime("%H:%M"), "value": r1(n[i]), "before": r1(b[i]), "expected": None, "z": None, "trip": True,
                         "stopped": i in stopped})
        nm = lambda i: names.loc[("B", i), "point"]
        text = (f"{' and '.join(nm(i) for i in stopped)} stopped at {t0.strftime('%H:%M')} "
                f"(from {' and '.join(f'{r1(b[i])}%' for i in stopped)} an hour earlier). Total load fell from {r1(tot_b)}% to {r1(tot_n)}%. "
                + (f"Load was back by {back.strftime('%H:%M') if back.normalize() == t0.normalize() else back.strftime('%b %d %H:%M')}." if back else "Load had not recovered 24 hours later."))
        return rows, text, (r1(tot_n), r1(tot_b))

    def sentence(rule, ev_list, a):
        if rule == "comp_trip":
            return f"Total compressor load fell to {r1(a.get('peak_value'))}% at {a['start'].strftime('%H:%M')} with no backup running."
        if not ev_list: return ""
        w = ev_list[0]
        if rule == "food_safety" and w.get("hours_above_41"):
            more = f" {len(ev_list) - 1} more sensor{'s' if len(ev_list) > 2 else ''} off normal at the same time." if len(ev_list) > 1 else ""
            hrs = w['hours_above_41']
            return f"{w['name']} peaked at {w['value']}°F at {w['time']} and was above 41°F for {hrs} hour{'s' if hrs != 1 else ''} (expected about {w['expected']}°F).{more}"
        u = {"degF": "°F", "pct_level": "%", "psig": " psig", "psid": " psid", "pct_open": "% open"}.get(w["unit"], "")
        more = f" {len(ev_list) - 1} more sensor{'s' if len(ev_list) > 2 else ''} off normal at the same time." if len(ev_list) > 1 else ""
        return f"{w['name']} read {w['value']}{u} at {w['time']}, expected about {w['expected']}{u} (z {w['z']:+}).{more}"

    dates = sorted(m.date.unique())
    index = []
    for day in dates:
        d0, d1 = pd.Timestamp(day), pd.Timestamp(day) + pd.Timedelta(hours=23)
        alerts = []
        for _, a in ev[(ev.start >= d0) & (ev.start <= d1)].iterrows():
            pts = [x for x in str(a.points).split(",") if x and x != "nan"]
            rules = str(a.rules).split(",")
            main_rule = max(rules, key=lambda r: ["sudden", "plant_event", "food_safety", "comp_trip", "receiver"].index(r) if r in ["sudden", "plant_event", "food_safety", "comp_trip", "receiver"] else 0)
            if main_rule == "comp_trip":
                evl, trip_text, trip_tot = trip_evidence(a.start)
            else:
                evl, trip_text = evidence(a.plant_code, pts, a.start, a.end, main_rule), None
            trip = raw[(raw.rule == "comp_trip") & (raw.start == a.start)]
            info = {"start": a.start, "peak_value": trip.peak_value.iloc[0] if len(trip) else None}
            first_role = names.loc[(a.plant_code, pts[0]), "role"] if pts and (a.plant_code, pts[0]) in names.index else "system"
            if main_rule == "comp_trip":
                fl = {"title": FLOOR_TITLE["comp_trip"], "room": "Compressors", "icon": "gear", "text": "Total load {0}, was {1} an hour before",
                      "nums": [[trip_tot[0], "pct_FLA", "value"], [trip_tot[1], "pct_FLA", "before"]], "at": a.start.strftime("%Y-%m-%d %H:%M")}
            elif evl:
                lead_role = names.loc[(a.plant_code, evl[0]["sensor"]), "role"]
                fl = floor_sensor(main_rule, evl[0], lead_role)
            else:
                fl = {"title": FLOOR_TITLE.get(main_rule, LEVEL_TITLE.get(main_rule, main_rule)), "room": pts[0] if pts else f"Plant {a.plant_code}",
                      "icon": ICON.get(main_rule, "temp"), "text": "", "nums": []}
            alerts.append({
                "exception_id": f"{main_rule}__Plant {a.plant_code}__{'+'.join(pts[:3]) or 'compressors'}__{day}__{a.start.strftime('%H%M')}",
                "plant": f"Plant {a.plant_code}", "date": day, "start": a.start.strftime("%H:%M"),
                "end": a.end.strftime("%H:%M") if a.end.normalize() == a.start.normalize() else a.end.strftime("%b %d %H:%M"),
                # A standing item that is getting worse re-notifies: shown as needing action, with trend and title saying so.
                "level": a["level"], "status": "new" if a.status == "getting worse" else a.status,
                "trend": "getting worse" if a.status == "getting worse" else None, "rule": main_rule, "rules": rules,
                "title": ("Getting worse: " if a.status == "getting worse" else "") + LEVEL_TITLE.get(main_rule, main_rule),
                "sensors": pts, "evidence": trip_text or sentence(main_rule, evl, info), "readings": evl[:6],
                "owner_role": OWNER.get(main_rule, "refrigeration_tech"), "respond": RESPOND[a["level"]],
                "what_to_check": CHECK.get(main_rule) if main_rule != "sudden" else CHECK.get(first_role, CHECK["room_other"]),
                "floor": fl, "window": [a.start.strftime("%Y-%m-%d %H:%M"), a.end.strftime("%Y-%m-%d %H:%M")]})
        # Phase 1 rule modules (ammonia, setpoint, operations records): shown on the day they start, and as a
        # standing item on later days while they last. The evidence sentence comes from the rule's own numbers.
        for a in extra[(extra.date <= day) & (extra.end_date >= day)].itertuples():
            pts = [x for x in str(a.points).split(",") if x and x != "nan"]
            first_day = a.date == day
            worse = a.status == "getting worse"
            # "getting worse" re-notifies an open issue; the current console knows only "new", so it is shown as
            # needing action with trend = "getting worse" and the title says so.
            status = ("new" if worse else a.status) if first_day else "standing item"
            alerts.append({
                "exception_id": f"{a.rule}__Plant {a.plant_code}__{'+'.join(pts[:3])}__{a.date}__{a.start.strftime('%H%M')}{'__worse' if worse else ''}",
                "plant": f"Plant {a.plant_code}", "date": day, "start": a.start.strftime("%H:%M") if first_day else "00:00",
                "end": a.end.strftime("%H:%M") if a.end.normalize() == a.start.normalize() else a.end.strftime("%b %d %H:%M"),
                "level": a.level, "status": status, "trend": "getting worse" if worse else None, "rule": a.rule, "rules": [a.rule],
                "family": a.family, "title": ("Getting worse: " if worse else "") + a.title, "sensors": pts, "evidence": a.detail, "readings": [],
                "owner_role": a.owner_role, "respond": RESPOND[a.level], "what_to_check": a.what_to_check,
                "floor": floor_extra(a, names, places), "window": [a.start.strftime("%Y-%m-%d %H:%M"), a.end.strftime("%Y-%m-%d %H:%M")]})
        sl = slow[(slow.start <= day) & (slow.end >= day)]
        dday = dm[dm.date == day]
        slow_list = []
        for s in sl.itertuples():
            nm = names.loc[(s.plant_code, s.point_id), "point"] if (s.plant_code, s.point_id) in names.index else s.point_id
            slow_list.append({"id": f"{s.rule}__Plant {s.plant_code}__{s.point_id}__{s.start}", "plant": f"Plant {s.plant_code}", "sensor": s.point_id,
                              "name": nm, "rule": s.rule, "title": LEVEL_TITLE[s.rule], "level": s.level, "since": s.start, "detail": plain(s),
                              "days_to_41F": r1(s.days_to_41F) if "days_to_41F" in s else None, "what_to_check": CHECK[s.rule],
                              "new_today": s.start == day, "floor": floor_slow(s, nm, dday)})
        # Ammonia: every detector with its calibration dates and that day's readings (all logged readings are below alarm).
        nd = nh3[nh3.date == day]
        dets = []
        for c in cal.itertuples():
            e = nd[nd.detector_id == c.detector_id]
            state = ("not known" if c.last_calibration > day else "overdue" if c.calibration_due <= day
                     else "due soon" if c.calibration_due <= (pd.Timestamp(day) + pd.Timedelta(days=30)).strftime("%Y-%m-%d") else "in date")
            dets.append({"id": c.detector_id, "plant": c.plant, "location": c.location, "last_calibration": c.last_calibration,
                         "calibration_due": c.calibration_due, "last_bump_test": c.last_bump_test, "calibration": state,
                         "warning_ppm": r1(c.warning_ppm), "alarm_ppm": r1(c.alarm_ppm), "readings_today": int(len(e)),
                         "peak_today": r1(e.peak_ppm.max()) if len(e) else None})
        ammonia = {"calibration_as_of": "2026-09-30", "detectors": dets,
                   "readings": [{"time": r.timestamp[11:16], "plant": r.plant, "detector": r.detector_id, "location": r.location,
                                 "ppm": r1(r.peak_ppm), "minutes": int(r.duration_min)} for r in nd.itertuples()]}
        plants, sensor_faults = {}, []
        today = m[m.date == day]
        tm = fc72.get(day, {})
        for p in cfg.PLANTS:
            t = today[today.plant_code == p]
            c = cov[(cov.plant_code == p) & (cov.date == day)]
            sensors = []
            for (pid,), g in t.groupby(["point_id"]):
                g = g.set_index("hour").reindex(range(24))
                rl = names.loc[(p, pid), "role"]
                if g.sensor_fault_day.fillna(False).any():
                    flag = g.quality_flag.dropna()
                    sensor_faults.append({"plant": f"Plant {p}", "sensor": pid, "name": names.loc[(p, pid), "point"],
                                          "problem": (flag[flag != ""].iloc[0] if (flag != "").any() else "unreliable").replace("_", " ")})
                f3 = tm.get((p, pid))
                f72 = [[r1(v) for v in f3[i]] for i in range(3)] if f3 is not None else [[None] * 72 for _ in range(3)]
                sensors.append({"id": pid, "name": names.loc[(p, pid), "point"], "unit": names.loc[(p, pid), "unit"], "role": rl,
                                "values": [r1(v) if u else None for v, u in zip(g.value_clean, g.usable.fillna(False))],
                                "expected": [r1(v) for v in g.exp_med], "band": [r1(cfg.Z_CUT * s) for s in g.exp_sig],
                                "z": [r1(v) for v in g.z], "forecast_tomorrow": f72[0][:24], "forecast_lo": f72[1][:24], "forecast_hi": f72[2][:24],
                                "forecast_72": {"fc": f72[0], "lo": f72[1], "hi": f72[2]},
                                "fault": bool(g.sensor_fault_day.fillna(False).any())})
            pa = [a for a in alerts if a["plant"] == f"Plant {p}" and a["status"] in NOTIFY]
            top = max([a["level"] for a in pa] + [s["level"] for s in slow_list if s["plant"] == f"Plant {p}" and s["new_today"]], key=lambda l: RANK.get(l, 0), default="Healthy")
            plants[p] = {"name": f"Plant {p}", "status": top,
                         "reports": {"expected": int(len(c)), "received": int(c.present.sum()),
                                     "missing": c[~c.present].report.tolist()},
                         "sensors": sensors}
        counts = {l: sum(1 for a in alerts if a["level"] == l and a["status"] in NOTIFY) for l in RANK}
        day_notices = [{"plant": f"Plant {n.plant_code}", "notice": n.detail} for n in notices[notices.date == day].itertuples()]
        bundle = {"date": day, "real": day.startswith("2026-06"), "plants": plants, "alerts": alerts, "slow": slow_list,
                  "sensor_faults": sensor_faults, "counts": counts, "data_health": day_notices, "ammonia": ammonia}
        (APP / "days" / f"{day}.json").write_text(json.dumps(bundle, separators=(",", ":")))
        index.append({"date": day, "real": bundle["real"], "counts": counts, "status": {p: plants[p]["status"] for p in plants}})
    (APP / "days.json").write_text(json.dumps(index, separators=(",", ":")))
    print(f"wrote {len(index)} day files to {APP}")
    j9 = json.loads((APP / "days" / "2026-06-09.json").read_text())
    print("June 9:", j9["counts"], {p: v["status"] for p, v in j9["plants"].items()})
    for a in j9["alerts"]:
        if a["status"] == "new": print(f"  {a['level']:9s} {a['plant']} {a['start']}-{a['end']} {a['title']}: {a['evidence']}")


if __name__ == "__main__":
    main()
