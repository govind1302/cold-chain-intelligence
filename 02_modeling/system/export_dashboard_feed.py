"""Build the data file of the Cold Chain Monitor design prototype (the claude.ai Design canvas
"Cold Chain Monitor Prototype"): outputs/dashboard_feed.json.

The prototype's screens (Overview, Alerts, Data health, Alert rules, Maintenance) all read this one file. It holds:
  data      the readings and operations records the screens show (rebuilt here from data/cleaned_v2):
            hourly readings of 72 monitored sensors, report coverage, energy, weather, schedule, dock doors,
            controller alarms, handheld rounds, ammonia detectors and readings, corrective work orders,
            non-routine shift-log entries, sensor faults from the cleaning flags
  model     the team model's results (run_all.py must have run first): every alert of every family with the
            model's level (Critical / Attention / Watch) and status (new, getting worse, standing item, explained),
            each sensor's verdict per day, its expected value and spread per hour (the band the sudden rule uses),
            and the latest 72-hour forecast. The screens compute no alert themselves.
Work orders and the shift log are shown to people as related records only; no model reads them (MODEL_CARD.md).

Usage:  python export_dashboard_feed.py            -> outputs/dashboard_feed.json
        python export_dashboard_feed.py --check F  -> also compare the data part with an earlier feed file F
"""
import hashlib
import json
import re
import sys

import numpy as np
import pandas as pd

import config as cfg
import detect
from freeze_check import VERSION as FROZEN_VERSION, changed_files, fingerprints

OUT_FILE = cfg.OUT / "dashboard_feed.json"
MODEL_NAME = "models v3.3 candidate"          # rule files differ from frozen v3.2 in expected.py and detect.py (PR #2)
PLANT_NAMES = {"A": "Plant A", "B": "Plant B", "C": "Plant C"}

# The sensors the prototype shows (id, label, group). Groups: cooler = the model's food-safety cold rooms (detect.COLD),
# freezer, room (work areas, docks, other rooms), engine, level, pressure, compressor (motor load), ambient (context).
POINTS = {
    "A": [
        ("ambient_temperature", "Ambient Temperature", "ambient"),
        ("discharge_pressure", "Discharge Pressure", "pressure"),
        ("hpr_v1_level", "HPR V1 Level", "level"),
        ("hvac_1", "HVAC-1", "room"),
        ("uc_11_12_cooler", "UC-11/12 Cooler", "cooler"),
        ("uc_13_14_cooler", "UC-13/14 Cooler", "cooler"),
        ("uc_15_16_cooler", "UC-15/16 Cooler", "cooler"),
        ("uc_17_18_cooler", "UC-17/18 Cooler", "cooler"),
        ("uc_19_20_cooler", "UC-19/20 Cooler", "cooler"),
        ("uc_1_engine_room", "UC-1 Engine Room", "engine"),
        ("uc_21_22_cooler", "UC-21/22 Cooler", "cooler"),
        ("uc_23_24_cooler", "UC-23/24 Cooler", "cooler"),
        ("uc_25", "UC-25", "cooler"),
        ("uc_26_c_temp_rm", "UC-26 C. Temp. Rm", "cooler"),
        ("uc_27_ret_packout", "UC-27 RET Packout", "room"),
        ("uc_28_ret_packout", "UC-28 RET Packout", "room"),
        ("uc_3_4_pre_weigh", "UC-3/4 Pre-Weigh", "cooler"),
        ("uc_5_ready_to_eat", "UC-5 Ready To Eat", "cooler"),
        ("uc_6_ready_to_eat", "UC-6 Ready To Eat", "cooler"),
        ("uc_7_ready_to_eat", "UC-7 Ready To Eat", "cooler"),
        ("uc_8_ready_to_eat", "UC-8 Ready To Eat", "cooler"),
        ("uc_9_10_cooler", "UC-9/10 Cooler", "cooler"),
        ("uf_3_qfm", "UF-3 QFM", "freezer"),
        ("uf_4_qfm", "UF-4 QFM", "freezer"),
        ("v2_liqui", "V2 Liquid Level", "level"),
        ("v4_liquid_level", "V4 Liquid Level", "level"),
    ],
    "B": [
        ("discharge_pressure", "Discharge Pressure", "pressure"),
        ("engine_room_temp", "Engine Room Temp.", "engine"),
        ("motor_load_c01", "Motor Load C01", "compressor"),
        ("motor_load_c02", "Motor Load C02", "compressor"),
        ("motor_load_c03", "Motor Load C03", "compressor"),
        ("motor_load_c04", "Motor Load C04", "compressor"),
        ("sf_1_spiral_freezer_1", "SF-1 Spiral Freezer 1", "freezer"),
        ("sf_2_spiral_freezer_2", "SF-2 Spiral Freezer 2", "freezer"),
        ("uc_10_ingred_cooler", "UC-10 Ingred. Cooler", "cooler"),
        ("uc_11_ingred_cooler", "UC-11 Ingred. Cooler", "cooler"),
        ("uc_12_maint_shop", "UC-12 Maint. Shop", "room"),
        ("uc_1_cook_room", "UC-1 Cook Room", "room"),
        ("uc_2_cook_room", "UC-2 Cook Room", "room"),
        ("uc_3_filling_room", "UC-3 Filling Room", "room"),
        ("uc_4_filling_room", "UC-4 Filling Room", "room"),
        ("uc_5_packing", "UC-5 Packing", "room"),
        ("uc_6_boxing_and_dock", "UC-6 Boxing and Dock", "room"),
        ("uc_7_boxing_and_dock", "UC-7 Boxing And Dock", "room"),
        ("uc_8_fin_goods_cooler", "UC-8 Fin. Goods Cooler", "cooler"),
        ("uc_9_fin_goods_cooler", "UC-9 Fin. Goods Cooler", "cooler"),
        ("uf_1_ingr_freezer", "UF-1 Ingr. Freezer", "freezer"),
        ("uf_2_ingr_freezer", "UF-2 Ingr. Freezer", "freezer"),
        ("uf_3_fin_goods_freez", "UF-3 Fin. Goods Freez.", "freezer"),
        ("uf_4_fin_goods_freez", "UF-4 Fin. Goods Freez.", "freezer"),
        ("v_2_liquid_level", "V-2 Liquid level", "level"),
        ("v_4_liquid_level", "V-4 Liquid Level", "level"),
    ],
    "C": [
        ("3_lane_chiller", "3 Lane Chiller", "room"),
        ("ambient_air", "Ambient Air", "ambient"),
        ("back_dock_temp", "Back Dock Temp", "room"),
        ("blast_freezer_temp", "Blast Freezer Temp", "freezer"),
        ("boxing_area_temp", "Boxing Area Temp", "room"),
        ("bulk_cooler_1", "Bulk Cooler 1", "cooler"),
        ("bulk_cooler_2", "Bulk Cooler 2", "cooler"),
        ("chicken_salad_area", "Chicken Salad Area", "room"),
        ("cold_pack_area_temp", "Cold Pack Area Temp", "room"),
        ("freezer", "Freezer", "freezer"),
        ("front_left_cooler", "Front Left Cooler", "cooler"),
        ("front_middle_cooler", "Front Middle Cooler", "cooler"),
        ("hallway_temp", "Hallway Temp", "room"),
        ("ice_builder", "Ice Builder", "room"),
        ("preweigh_room_temp", "Preweigh Room Temp", "room"),
        ("protein_room_back", "Protein Room Back", "room"),
        ("protein_room_front", "Protein Room Front", "room"),
        ("queso_area_temp_1", "Queso Area Temp 1", "room"),
        ("queso_cup_chiller", "Queso Cup Chiller", "cooler"),
        ("vacuum_packaging_area", "Vacuum Packaging Area", "room"),
    ],
}
# Shift-log entries that are routine (left out; only notable entries are shown as related records).
ROUTINE = re.compile(r"^(Nothing to report|Rounds complete|Bulk coolers steady|Ice builder cycling normal|Defrost cycles normal"
                     r"|Drained oil pots|Dock busy|Checked condenser fans|Engine room checks OK|Checked V-2 and V-4 levels"
                     r"|Weekly standby exercise|C-\d lead this week|Truck at D\d early|Ammonia detector bump test passed"
                     r"|Blast freezer loaded|Spirals started|Sanitation (complete|done)|Pumped down V4)", re.I)
LEVELS = {"Watch": 2, "Attention": 3, "Critical": 4}
NOTIFY = ("new", "getting worse")
RULE_TITLES = {
    "sudden": "Reading far outside its expected range", "food_safety": "Cold room above 41°F",
    "receiver": "Receiver empty during production", "comp_trip": "Compressor trip, no backup",
    "plant_event": "Several sensors off normal at once", "peak_rising": "Recurring daily peak far above normal",
    "peak_trend": "Recurring daily peak rising", "drift": "Slow drift from the April-May normal",
}
FLAG_TITLES = {"sensor_disconnected": "Sensor not reading", "stuck_value": "Sensor stuck on one value",
               "implausible_value": "Impossible readings", "export_truncated_zero_fill": "Export wrote zeros (outage)"}
FAMILY_SOURCE = {"controller": "detect.py", "ammonia": "ammonia.py", "setpoint": "setpoints.py",
                 "operations": "ops_rules.py", "compressor": "compressor_health.py", "data": "cleaning flags"}


def r1(x, nd=1):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), nd)


def ops(name):
    return pd.read_csv(cfg.OPS / name)


# ---------------------------------------------------------------- data part
def hourly(p):
    h = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_hourly_long.csv", low_memory=False)
    h = h.drop_duplicates(["point_id", "timestamp"])
    h = h[h.point_id.isin([x[0] for x in POINTS[p]])]
    h["hour"] = pd.to_datetime(h.timestamp).dt.hour
    return h


def plant_days(p, dates, labels):
    h = hourly(p)
    cov = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_coverage.csv")
    reports = sorted(cov.report.unique())
    en = ops("utility_energy_daily_2026-04_to_09.csv").query("plant == @PLANT_NAMES[@p]").set_index("date")
    wx = ops("weather_service_hourly_2026-04_to_09.csv").query("plant == @PLANT_NAMES[@p]")
    wx = wx.assign(date=wx.timestamp_local.str[:10], hour=wx.timestamp_local.str[11:13].astype(int))
    sch = ops("production_and_sanitation_schedule_2026-04_to_09.csv").query("plant == @PLANT_NAMES[@p]")
    doors = ops("dock_door_events_2026-04_to_09.csv").query("plant == @PLANT_NAMES[@p]")
    alarms = ops("controller_alarm_history_2026-04_to_09.csv").query("plant == @PLANT_NAMES[@p]")
    alarms = alarms.assign(date=alarms.alarm_start.str[:10])
    days = {}
    for d in dates:
        hd = h[h.date == d]
        day = {"h": {}}
        for pid, g in hd.groupby("point_id"):
            arr = [None] * 24
            for hr, v in zip(g.hour, g.value_clean):
                arr[hr] = r1(v)
            day["h"][pid] = arr
        c = cov[cov.date == d]
        present = set(c[c.present].report)
        day["reports"] = [len(present), len(reports)]
        day["missing"] = [r for r in reports if r not in present]
        if d in en.index:
            e = en.loc[d]
            day["energy"] = {"kwh": int(e.kwh), "peak_kw": int(e.peak_kw), "cdd": float(e.cooling_degree_days_F),
                             "prod_h": float(e.scheduled_production_hours)}
        w = wx[wx.date == d]
        if len(w):
            arr = [None] * 24
            for hr, v in zip(w.hour, w.temp_F):
                arr[hr] = r1(v)
            day["wx"] = arr
        day["sched"] = [{"activity": s.activity, "start": s.start if isinstance(s.start, str) else "",
                         "end": s.end if isinstance(s.end, str) else "", "note": s.notes if isinstance(s.notes, str) else ""}
                        for s in sch[sch.date == d].itertuples()]
        dd = doors[doors.date == d]
        if len(dd):
            day["doors"] = {door: [r1(g.open_minutes.sum()), int(len(g))] for door, g in dd.groupby("door")}
        al = alarms[alarms.date == d]
        if len(al):
            day["alarms"] = [int(len(al)), int((al.acknowledged.astype(str).str.lower() != "true").sum())]
        days[d] = day
    return days


def sensor_issues(p):
    """Runs of cleaning-flagged hours per sensor and flag. A run ends only when the sensor gives a valid reading
    (days with no export in between do not end it)."""
    h = hourly(p)
    out = []
    ok_days = h[h.value_clean.notna()].groupby("point_id").date.agg(lambda s: sorted(set(s)))
    for flag in list(cfg.SENSOR_FAULT_FLAGS) + ["export_truncated_zero_fill"]:
        f = h[h.quality_flag.fillna("").str.contains(flag)]
        for pid, g in f.groupby("point_id"):
            ds = sorted(g.date.unique())
            good = ok_days.get(pid, [])
            run = [ds[0]]
            for d in ds[1:] + [None]:
                if d is not None and not any(run[-1] < x < d for x in good):
                    run.append(d); continue
                hrs = int(g[g.date.between(run[0], run[-1])].shape[0])
                out.append({"point": pid, "flag": flag, "first": run[0], "last": run[-1], "hours": hrs})
                if d is not None: run = [d]
    return sorted(out, key=lambda x: (x["first"], x["point"]))


def data_part(dates):
    plants = {}
    ar = ops("asset_register.csv")
    rounds = ops("field_rounds_handheld_2026-04_to_09.csv")
    for p in cfg.PLANTS:
        labels = {pid: lab for pid, lab, _ in POINTS[p]}
        lab2id = {lab: pid for pid, lab in labels.items()}
        dk = ar[(ar.plant == PLANT_NAMES[p]) & (ar.asset_type == "Dock door")]
        rp = rounds[(rounds.plant == PLANT_NAMES[p]) & (rounds.unit == "degF") & rounds.point.isin(lab2id)]
        plants[p] = {
            "name": PLANT_NAMES[p],
            "points": [{"id": pid, "label": lab, "group": grp, "unit": ""} for pid, lab, grp in POINTS[p]],
            "days": plant_days(p, dates, labels),
            "sensorIssues": sensor_issues(p),
            "doorServes": {a.asset_id.split("-")[-1]: a.serves for a in dk.itertuples()},
            "rounds": [{"d": t[:10], "h": int(t[11:13]), "id": lab2id[pt], "v": r1(v)}
                       for t, pt, v in zip(rp.timestamp, rp.point, rp.reading)],
        }
    inv = pd.concat([pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_point_inventory.csv").assign(plant_code=p) for p in cfg.PLANTS])
    units = {(r.plant_code, r.point_id): r.unit for r in inv.itertuples()}
    for p in cfg.PLANTS:
        for pt in plants[p]["points"]:
            pt["unit"] = units[(p, pt["id"])]
    ev = ops("ammonia_detector_events_2026-04_to_09.csv")
    cal = ops("ammonia_detector_calibration_status_2026-09-30.csv")
    wo = ops("cmms_work_orders_2026-04_to_09.csv")
    wo = wo[(wo.wo_type == "CM") & wo.priority.isin(["Medium", "High"])]
    sl = ops("operator_shift_log_2026-04_to_09.csv")
    sl = sl[~sl.entry.str.match(ROUTINE)]
    alarm_months = sorted(ops("controller_alarm_history_2026-04_to_09.csv").alarm_start.str[:7].unique())
    s = lambda x: x if isinstance(x, str) else ""
    return {
        "plants": plants,
        "alarmMonths": alarm_months,
        "ammonia": {
            "events": [{"ts": e.timestamp, "plant": e.plant[-1], "det": e.detector_id, "loc": e.location,
                        "min": int(e.duration_min), "ppm": r1(e.peak_ppm)} for e in ev.itertuples()],
            "detectors": [{"id": c.detector_id, "plant": c.plant[-1], "loc": c.location, "lastCal": c.last_calibration,
                           "calDue": c.calibration_due, "lastBump": c.last_bump_test, "warn": int(c.warning_ppm),
                           "alarm": int(c.alarm_ppm)} for c in cal.itertuples()],
            "asOf": "2026-09-30"},
        "workOrders": [{"wo": w.wo_id, "plant": w.plant[-1], "asset": w.asset_id, "type": w.wo_type, "priority": w.priority,
                        "opened": w.opened, "completed": s(w.completed), "desc": w.description, "notes": s(w.notes)}
                       for w in wo.sort_values("opened").itertuples()],
        "shiftLog": [{"ts": x.timestamp, "plant": x.plant[-1], "role": x.author_role, "entry": x.entry}
                     for x in sl.sort_values("timestamp").itertuples()],
    }


# ---------------------------------------------------------------- model part
def load_expected():
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    keep = {(p, pid) for p in cfg.PLANTS for pid, _, _ in POINTS[p]}
    m = m[[(p, i) in keep for p, i in zip(m.plant_code, m.point_id)]].copy()
    m["judged"] = detect.judged_state(m)
    return m


def fmt_ts(t, end=False):
    t = pd.Timestamp(t)
    return t.strftime("%Y-%m-%d %H:") + ("59" if end else "00")


def label_of(p, pid, labels, inv_labels, det_loc):
    if pid in labels[p]: return labels[p][pid]
    if pid.startswith("door_"): return "Door " + pid[5:]
    if pid.startswith("GD-"): return pid + (" (" + det_loc[pid] + ")" if pid in det_loc else "")
    if pid == "compressors": return "Compressors"
    return inv_labels.get((p, pid), pid)


def model_alerts(m, labels):
    """Every alert of every family, in the prototype's alert layout, with the model's level and status."""
    inv = pd.concat([pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_point_inventory.csv").assign(plant_code=p) for p in cfg.PLANTS])
    inv_labels = {(r.plant_code, r.point_id): r.point_label for r in inv.itertuples()}
    det_loc = dict(zip(ops("ammonia_detector_calibration_status_2026-09-30.csv").detector_id,
                       ops("ammonia_detector_calibration_status_2026-09-30.csv").location))
    mm = m.set_index(["plant_code", "point_id", "timestamp"]).sort_index()
    rows = []

    def evidence(p, pids, s, e, rule):
        """Plain numbers for the alert's main sensor (the warmest room for food safety, else the largest |z|): the worst
        hour in the window and what was expected."""
        def worst(pid):
            try:
                w = mm.loc[(p, pid)].loc[s:e]
            except KeyError:
                return -np.inf
            w = w[w.usable]
            return -np.inf if w.empty else (w.value_clean.max() if rule == "food_safety" else w.z.abs().max())
        for pid in sorted(pids, key=worst, reverse=True):
            try:
                w = mm.loc[(p, pid)].loc[s:e]
            except KeyError:
                continue
            w = w[w.usable]
            if w.empty: continue
            if rule == "food_safety":
                over = w[w.value_clean > 41]
                return f"{label_of(p, pid, labels, inv_labels, det_loc)}: peak {w.value_clean.max():.1f}°F, {len(over)} h above 41°F"
            i = w.z.abs().idxmax()
            r = w.loc[i]
            u = {"degF": "°F", "pct_level": "%", "pct_FLA": "% FLA"}.get(r.unit, " " + r.unit)
            return (f"{label_of(p, pid, labels, inv_labels, det_loc)}: {r.value_clean:.1f}{u} at {i:%H:%M} against "
                    f"{r.exp_med:.1f}{u} expected (spread {r.exp_sig:.1f}, z {r.z:+.1f})")
        return ""

    ev = pd.read_csv(cfg.OUT / "alerts_events.csv")
    raw = pd.read_csv(cfg.OUT / "alerts_raw.csv")
    for r in ev.itertuples():
        rules = r.rules.split(",")
        rule = next((x for x in ["comp_trip", "receiver", "plant_event", "food_safety", "sudden"] if x in rules), rules[0])
        pids = [x for x in (r.points.split(",") if isinstance(r.points, str) else []) if x]
        if "comp_trip" in rules and "compressors" not in pids: pids = ["compressors"] + pids
        s, e = pd.Timestamp(r.start), pd.Timestamp(r.end)
        if rule == "comp_trip":
            tr = raw[(raw.plant_code == r.plant_code) & (raw.rule == "comp_trip") & (pd.to_datetime(raw.start).between(s, e))]
            detail = f"Total motor load fell to {tr.peak_value.min():.0f}% FLA from the hour before; no machine picked it up" if len(tr) else "Total motor load fell with no backup"
        elif rule == "plant_event":
            n = len(set(pids))
            cold = [x for x in pids if x in detect.COLD.get(r.plant_code, [])]
            detail = f"{n} sensors off normal in the same hours ({len(cold)} cold rooms)"
            ev1 = evidence(r.plant_code, [x for x in pids if x in detect.COLD.get(r.plant_code, [])] or pids, s, e, "food_safety" if "food_safety" in rules else "sudden")
            if ev1: detail += "; " + ev1
        elif rule == "receiver":
            w = mm.loc[(r.plant_code, "hpr_v1_level")].loc[s:e] if (r.plant_code, "hpr_v1_level") in mm.index.droplevel(2) else pd.DataFrame()
            detail = f"HPR V1 Level at or below 1% for {int((w.value_clean <= 1).sum())} h during production" if len(w) else "Receiver at or below 1%"
        else:
            detail = evidence(r.plant_code, pids, s, e, rule)
        if isinstance(r.detail, str) and r.detail: detail = (detail + "; " if detail else "") + r.detail
        rows.append({"plant": r.plant_code, "start": fmt_ts(s), "end": fmt_ts(e, True), "rule": rule,
                     "rules": rules, "title": RULE_TITLES.get(rule, rule), "level": r.level, "status": r.status,
                     "pointIds": pids, "detail": detail, "family": "controller", "check": ""})
    sl = pd.read_csv(cfg.OUT / "alerts_slow.csv")
    for r in sl.itertuples():
        rows.append({"plant": r.plant_code, "start": r.start + " 00:00", "end": r.end + " 23:59", "rule": r.rule, "rules": [r.rule],
                     "title": RULE_TITLES.get(r.rule, r.rule), "level": r.level, "status": r.status, "pointIds": [r.point_id],
                     "detail": f"{r.detail}; {r.days} day(s) in this episode", "family": "controller", "check": ""})
    for fname, fam in [("alerts_ammonia.csv", "ammonia"), ("alerts_setpoint.csv", "setpoint"), ("alerts_ops.csv", "operations"),
                       ("alerts_compressor.csv", "compressor")]:
        x = pd.read_csv(cfg.OUT / fname)
        for r in x.itertuples():
            pids = r.points.split(",") if isinstance(r.points, str) else []
            rows.append({"plant": r.plant_code, "start": fmt_ts(r.start), "end": fmt_ts(r.end, True), "rule": r.rule, "rules": [r.rule],
                         "title": r.title, "level": r.level, "status": r.status, "pointIds": pids, "detail": r.detail,
                         "family": fam, "check": r.what_to_check if isinstance(r.what_to_check, str) else ""})
    a = pd.DataFrame(rows)
    # Standing items and explained alerts are listed every day by the model; the inbox shows one row per run of them
    # (same plant, sensors, rule and status, at most 3 days apart). Alerts that notify are never merged.
    a["key"] = a.plant + "|" + a.pointIds.map(",".join) + "|" + a.rule + "|" + a.status
    a = a.sort_values(["key", "start"]).reset_index(drop=True)
    quiet = ~a.status.isin(NOTIFY)
    gap = pd.to_datetime(a.start.str[:10]) - pd.to_datetime(a.end.shift().str[:10])
    new_run = ~quiet | (a.key != a.key.shift()) | ~quiet.shift(fill_value=False) | (gap.dt.days > 3)
    a["run"] = new_run.cumsum()
    lvl_max = lambda s: max(s, key=LEVELS.get)
    g = a.groupby("run")
    a = g.agg(plant=("plant", "first"), start=("start", "min"), end=("end", "max"), rule=("rule", "first"), rules=("rules", "first"),
              title=("title", "first"), level=("level", lvl_max), status=("status", "first"), pointIds=("pointIds", "first"),
              detail=("detail", "last"), family=("family", "first"), check=("check", "first"),
              n=("start", lambda s: s.str[:10].nunique())).reset_index(drop=True)
    a = a.sort_values(["start", "plant"]).reset_index(drop=True)
    out = []
    for i, r in enumerate(a.itertuples()):
        pts = [label_of(r.plant, x, labels, inv_labels, det_loc) for x in r.pointIds]
        out.append({"plant": r.plant, "start": r.start, "end": r.end, "rule": r.rule, "rules": r.rules,
                    "title": r.title, "priority": r.level, "status": r.status, "notify": r.status in NOTIFY,
                    "points": pts, "pointIds": list(r.pointIds), "detail": r.detail, "n": int(r.n), "check": r.check,
                    "family": r.family, "source": f"{MODEL_NAME} · {FAMILY_SOURCE.get(r.family, r.family)}"})
    return out


def data_issue_alerts(plants):
    out = []
    for p in cfg.PLANTS:
        lab = {pt["id"]: pt["label"] for pt in plants[p]["points"]}
        iss = plants[p]["sensorIssues"]
        zero = [s for s in iss if s["flag"] == "export_truncated_zero_fill"]
        for s in [s for s in iss if s["flag"] != "export_truncated_zero_fill"]:
            out.append({"plant": p, "start": s["first"] + " 00:00", "end": s["last"] + " 23:59", "rule": s["flag"], "rules": [s["flag"]],
                        "title": FLAG_TITLES[s["flag"]], "priority": "Data issue", "status": "data health", "notify": False,
                        "points": [lab[s["point"]]], "pointIds": [s["point"]], "detail": f"{s['hours']} hourly values blanked",
                        "n": 1, "check": "", "family": "data", "source": "cleaning flags"})
        for d in sorted({s["first"] for s in zero}):
            z = [s for s in zero if s["first"] == d]
            out.append({"plant": p, "start": d + " 14:00", "end": d + " 23:59", "rule": "export_truncated_zero_fill",
                        "rules": ["export_truncated_zero_fill"], "title": FLAG_TITLES["export_truncated_zero_fill"],
                        "priority": "Data issue", "status": "data health", "notify": False,
                        "points": [f"{len(z)} points"], "pointIds": [s["point"] for s in z],
                        "detail": f"{sum(s['hours'] for s in z)} hourly values blanked", "n": 1, "check": "",
                        "family": "data", "source": "cleaning flags"})
    return out


def verdicts(m, alerts, plants):
    """Each sensor's verdict per day: [level 0/2/3/4, reason, hours, tag] (tag: '', standing, explained, worse, info, off)."""
    best = {}
    rank = lambda lv, tag: (lv, tag in ("", "worse"))       # highest level first; a notifying alert wins a tie
    raw = pd.read_csv(cfg.OUT / "alerts_raw.csv")
    ev = pd.read_csv(cfg.OUT / "alerts_events.csv")
    ev_status = dict(zip(ev.event, ev.status)) if "event" in ev else {}

    def put(p, pid, d, lv, reason, hours, tag):
        k = (p, pid, d)
        cur = best.get(k)
        if cur is None or rank(lv, tag) > rank(cur[0], cur[3]):
            best[k] = [lv, reason, sorted(set(hours)), tag]

    tag_of = lambda st: "" if st == "new" else "worse" if st == "getting worse" else "standing" if st == "standing item" else "explained"
    rule_txt = {"sudden": "Far outside its expected range", "food_safety": "Above 41°F", "receiver": "Receiver at or below 1% in production"}
    for r in raw.itertuples():
        if r.rule not in rule_txt or r.point_id in ("plant", "compressors"): continue
        st = ev_status.get(r.event, "new")
        s, e = pd.Timestamp(r.start), pd.Timestamp(r.end)
        for d in pd.date_range(s.normalize(), e.normalize()):
            ds = d.strftime("%Y-%m-%d")
            hrs = [t.hour for t in pd.date_range(max(s, d), min(e, d + pd.Timedelta(hours=23)), freq="h")]
            why = f"{rule_txt[r.rule]} for {r.hours} h in a row" + (f", peak {r.peak_value:.1f}°F" if r.rule == "food_safety" else f" (z {r.peak_z:.1f})" if r.rule == "sudden" else "")
            if st != "new": why += " · " + st
            put(r.plant_code, r.point_id, ds, LEVELS[r.level], why, hrs, tag_of(st))
    for a in alerts:
        if a["family"] == "data": continue
        if a["rule"] in rule_txt and a["status"] == "new": continue          # already placed hour by hour from alerts_raw
        s, e = pd.Timestamp(a["start"]), pd.Timestamp(a["end"])
        ids = list(a["pointIds"])
        if a["rule"] == "comp_trip": ids = [pid for pid, _, g in POINTS[a["plant"]] if g == "compressor"]
        for d in pd.date_range(s.normalize(), e.normalize()):
            ds = d.strftime("%Y-%m-%d")
            hrs = [t.hour for t in pd.date_range(max(s, d), min(e, d + pd.Timedelta(hours=23)), freq="h")] if a["rule"] in ("comp_trip", "plant_event", "food_safety", "sudden", "receiver") else []
            why = a["title"] + (" · " + a["status"] if a["status"] != "new" else "")
            for pid in ids:
                put(a["plant"], pid, ds, LEVELS.get(a["priority"], 2), why, hrs, tag_of(a["status"]))
    # Healthy and not-judged reasons
    usable = m[m.usable]
    day_max = usable.groupby(["plant_code", "point_id", "date"]).value_clean.max()
    judged = m.groupby(["plant_code", "point_id", "date"]).judged.sum()
    out = {p: {} for p in cfg.PLANTS}
    for p in cfg.PLANTS:
        for pid, _, grp in POINTS[p]:
            for d in plants[p]["days"]:
                k = (p, pid, d)
                if k in best:
                    out[p].setdefault(d, {})[pid] = best[k]; continue
                if (p, pid, d) not in day_max.index: continue                  # no valid reading: the screen says so
                if grp == "ambient" or detect.role(p, pid, "degF") == "context":
                    v = [0, "Context only, never alerts", [], "info"]
                elif (p, pid) in detect.CYCLED and judged.get(k, 0) == 0:
                    state = detect.CYCLED[(p, pid)]
                    v = [0, "Not judged today: judged only while production is " + ("running" if state == "running" else "off")
                         + " (production-cycled)", [], "off"]
                elif grp == "cooler":
                    mx = day_max[k]
                    v = [0, "At or below 41°F all day" if mx <= 41 else f"Peak {mx:.1f}°F, above 41°F for less than 2 h in a row", [], ""]
                elif grp == "compressor":
                    v = [0, "No trip and no health alert", [], ""]
                else:
                    v = [0, "Within its expected range", [], ""]
                out[p].setdefault(d, {})[pid] = v
    return out


def bands(m):
    """Expected value and spread per sensor, day and hour (expected_final.pkl): md, sg arrays of 24."""
    out = {p: {} for p in cfg.PLANTS}
    m = m.assign(hour=m.timestamp.dt.hour)
    for (p, pid, d), g in m[m.exp_med.notna()].groupby(["plant_code", "point_id", "date"]):
        md, sg = [None] * 24, [None] * 24
        for hr, a, b in zip(g.hour, g.exp_med, g.exp_sig):
            md[hr], sg[hr] = r1(a, 2), r1(b, 2)
        out[p].setdefault(d, {})[pid] = [md, sg]
    return out


def forecast():
    fc = pd.read_csv(cfg.OUT / "forecast_next.csv")
    out = {"start": fc.timestamp.min()[:16] if len(fc) else "", "hours": 72, "plants": {p: {} for p in cfg.PLANTS}}
    t0 = pd.Timestamp(fc.timestamp.min()) if len(fc) else None
    for (p, pid), g in fc.groupby(["plant_code", "point_id"]):
        if pid not in {x[0] for x in POINTS[p]}: continue
        arr = [[None] * 72, [None] * 72, [None] * 72, ""]
        for t, a, lo, hi, meth in zip(g.timestamp, g.fc, g.lo, g.hi, g.method):
            i = int((pd.Timestamp(t) - t0) / pd.Timedelta(hours=1))
            if 0 <= i < 72: arr[0][i], arr[1][i], arr[2][i], arr[3] = r1(a, 2), r1(lo, 2), r1(hi, 2), meth
        out["plants"][p][pid] = arr
    return out


def model_params():
    """The model's rules and settings as the Alert rules screen shows them (read-only)."""
    return {"Z_CUT": cfg.Z_CUT, "MIN_RUN": cfg.MIN_RUN, "ROLL_WEEKDAYS": cfg.ROLL_WEEKDAYS, "ROLL_WEEKENDS": cfg.ROLL_WEEKENDS,
            "ROLL_MIN": cfg.ROLL_MIN, "REBASE_AFTER": cfg.REBASE_AFTER, "SPREAD_FLOOR": cfg.SPREAD_FLOOR,
            "MIN_DELTA": detect.MIN_DELTA, "MIN_DELTA_SYSTEM": detect.MIN_DELTA_SYSTEM, "MIN_HOURS": detect.MIN_HOURS,
            "MANY_COLD_ROOMS": detect.MANY_COLD_ROOMS, "TRIP_MIN_HOURS": detect.TRIP_MIN_HOURS,
            "WORSE_FACTOR": detect.WORSE_FACTOR, "WORSE_STEP": detect.WORSE_STEP, "TRAIN": list(cfg.TRAIN)}


def build():
    dates = [d.strftime("%Y-%m-%d") for d in pd.date_range(cfg.TRAIN[0], cfg.TEST[1])]
    feed = data_part(dates)
    labels = {p: {pid: lab for pid, lab, _ in POINTS[p]} for p in cfg.PLANTS}
    m = load_expected()
    alerts = model_alerts(m, labels) + data_issue_alerts(feed["plants"])
    alerts.sort(key=lambda a: (a["start"], a["plant"], a["rule"]))
    for i, a in enumerate(alerts):
        a["id"] = f"{a['plant']}-{i + 1:04d}"
    v, b = verdicts(m, alerts, feed["plants"]), bands(m)
    for p in cfg.PLANTS:
        for d, day in feed["plants"][p]["days"].items():
            day["v"] = v[p].get(d, {})
            day["m"] = b[p].get(d, {})
    sizes = {**detect.MIN_DELTA, **detect.MIN_DELTA_SYSTEM}
    for p in cfg.PLANTS:
        for pt in feed["plants"][p]["points"]:
            rl = detect.role(p, pt["id"], pt["unit"])
            pt["role"] = rl
            pt["size"] = sizes.get(rl, sizes.get(pt["unit"], None))
    changed = changed_files()
    fp = hashlib.sha256("".join(fingerprints().sha256).encode()).hexdigest()[:16]     # same as run_night.py's manifest
    feed.update({
        "generated": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
        "model": {"name": MODEL_NAME, "frozen": FROZEN_VERSION, "differsFromFrozen": changed, "ruleFilesFingerprint": fp,
                  "params": model_params(), "realMonth": "2026-06",
                  "note": "Alerts, verdicts, expected ranges and the forecast come from the team model (02_modeling/system). "
                          "June is real plant data (8 days at Plants A and B, 6 at Plant C); the other months are simulated."},
        "alerts": alerts,
        "forecast": forecast(),
        "dates": dates,
    })
    return feed


def check(feed, old_file):
    """Compare the data part with an earlier feed file (for example the prototype's first hand-built feed)."""
    old = json.load(open(old_file))
    print(f"dates: {len(feed['dates'])} vs {len(old['dates'])}")
    for p in cfg.PLANTS:
        a, b = feed["plants"][p], old["plants"][p]
        same_h = diff_h = 0
        other = {k: 0 for k in ["reports", "missing", "energy", "wx", "sched", "doors", "alarms"]}
        for d in b["days"]:
            x, y = a["days"].get(d, {}), b["days"][d]
            for pid, arr in y.get("h", {}).items():
                if x.get("h", {}).get(pid) == arr: same_h += 1
                else: diff_h += 1
            for k in other:
                if x.get(k) != y.get(k): other[k] += 1
        print(f"Plant {p}: hourly arrays same {same_h}, different {diff_h}; days with a different field: {other}; "
              f"sensorIssues {len(a['sensorIssues'])} vs {len(b['sensorIssues'])}; rounds {len(a['rounds'])} vs {len(b['rounds'])}; "
              f"doorServes same {a['doorServes'] == b['doorServes']}")
    for k in ["workOrders", "shiftLog"]:
        print(f"{k}: {len(feed[k])} vs {len(old[k])}")
    print(f"ammonia events {len(feed['ammonia']['events'])} vs {len(old['ammonia']['events'])}, detectors same "
          f"{feed['ammonia']['detectors'] == old['ammonia']['detectors']}; alarmMonths same {feed['alarmMonths'] == old['alarmMonths']}")


if __name__ == "__main__":
    feed = build()
    OUT_FILE.write_text(json.dumps(feed, separators=(",", ":"), ensure_ascii=False))
    a = pd.DataFrame(feed["alerts"])
    print(f"saved {OUT_FILE} ({OUT_FILE.stat().st_size / 1e6:.1f} MB), {MODEL_NAME}; rule files differ from frozen "
          f"{FROZEN_VERSION} in: {', '.join(feed['model']['differsFromFrozen']) or 'nothing'}")
    print("alerts by family and level:\n", a.groupby(["family", "priority"]).size().unstack(fill_value=0))
    print("notifying alerts:", int(a.notify.sum()), "| standing/explained rows (runs merged):", int((~a.notify & a.family.ne("data")).sum()))
    if "--check" in sys.argv:
        check(feed, sys.argv[sys.argv.index("--check") + 1])
