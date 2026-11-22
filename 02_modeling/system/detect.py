"""Steps 2-4: turn expected values into alerts for all three plants.

Rules (client alert levels: Watch, Attention, Critical):
  sudden      a sensor stays beyond its expected band (|z| > 3.5) for 2+ hours            -> Watch
  food_safety a cold room reads above 41F for 2+ hours in a row                          -> Attention
  receiver    Plant A receiver at 1% or less for 2+ hours during production (6am-10pm)    -> Critical
  comp_trip   a running compressor stops and total plant load drops 40%+ (no backup)      -> Critical
  plant_event 3+ sensors beyond band in the same hours become one event                  -> Watch,
              or Attention if 2+ cold rooms are above 41F
  peak_rising a recurring daily peak (same time each day) is far above its recent normal  -> Watch
  drift       a sensor's daily level moves away from its April-May normal for 2+ days     -> Watch
Then:  standing items (same sensor alerting most days), sanitation-window explanations,
       planned firmware work, and sensor-fault notices. Only information known at the time is used.
"""
import re

import numpy as np
import pandas as pd
from scipy.stats import theilslopes

import config as cfg

COLD = {"A": ["uc_3_4_pre_weigh", "uc_5_ready_to_eat", "uc_6_ready_to_eat", "uc_7_ready_to_eat", "uc_8_ready_to_eat",
              "uc_9_10_cooler", "uc_11_12_cooler", "uc_13_14_cooler", "uc_15_16_cooler", "uc_17_18_cooler",
              "uc_19_20_cooler", "uc_21_22_cooler", "uc_23_24_cooler", "uc_25", "uc_26_c_temp_rm"],
        "B": ["uc_8_fin_goods_cooler", "uc_9_fin_goods_cooler", "uc_10_ingred_cooler", "uc_11_ingred_cooler"],
        "C": ["bulk_cooler_1", "bulk_cooler_2", "front_left_cooler", "front_middle_cooler", "queso_cup_chiller"]}
CONTEXT = {"ambient_temperature", "ambient_air", "hvac_1"}
COMP = re.compile(r"_c0[1-4]$")
WASHDOWN = {"A": ["uc_3_4_pre_weigh", "uc_5_ready_to_eat", "uc_6_ready_to_eat", "uc_7_ready_to_eat", "uc_8_ready_to_eat"],
            "C": ["protein_room_front", "protein_room_back", "preweigh_room_temp", "vacuum_packaging_area"]}
SPIRALS = ["sf_1_spiral_freezer_1", "sf_2_spiral_freezer_2"]
# A deviation must also be big enough to matter on the floor, and last long enough.
MIN_DELTA = {"cold_room": 2.0, "freezer": 5.0, "engine": 8.0, "room_other": 5.0}
MIN_DELTA_SYSTEM = {"psig": 10.0, "psid": 5.0, "pct_level": 8.0, "pct_open": 15.0}
MIN_HOURS = {"cold_room": 2, "system": 2, "freezer": 3, "engine": 3, "room_other": 3}


def role(plant, pid, unit):
    if pid in CONTEXT or re.search(r"dock|hallway", pid): return "context"
    if COMP.search(pid): return "compressor"
    if pid in COLD.get(plant, []): return "cold_room"
    if re.match(r"^(uf_|sf_|freezer|blast)", pid): return "freezer"
    if "engine_room" in pid: return "engine"
    if unit != "degF": return "system"
    return "room_other"


def runs(df, flag_col, min_run):
    """Consecutive-hour runs where flag is True, per plant and point. Returns one row per run."""
    d = df[df[flag_col]].sort_values(["plant_code", "point_id", "timestamp"])
    if d.empty: return pd.DataFrame()
    gap = d.groupby(["plant_code", "point_id"])["timestamp"].diff().ne(pd.Timedelta(hours=1))
    d = d.assign(run=gap.cumsum())
    r = d.groupby("run").agg(plant_code=("plant_code", "first"), point_id=("point_id", "first"),
                             start=("timestamp", "min"), end=("timestamp", "max"), hours=("timestamp", "size"),
                             peak_z=("z", lambda s: s.abs().max()), peak_value=("value_clean", "max"),
                             low_value=("value_clean", "min"))
    return r[r.hours >= min_run].reset_index(drop=True)


def hourly_alerts(m):
    m = m.copy()
    m["role"] = [role(p, i, u) for p, i, u in zip(m.plant_code, m.point_id, m.unit)]
    ok = m.usable & m.z.notna()
    warm_side = m.role.isin(["cold_room", "freezer", "engine", "room_other"])
    delta = m.role.map(MIN_DELTA).fillna(m.unit.map(MIN_DELTA_SYSTEM)).fillna(np.inf)
    dev = m.value_clean - m.exp_med
    big = np.where(warm_side, dev >= delta, dev.abs() >= delta)
    beyond = np.where(warm_side, m.z > cfg.Z_CUT, m.z.abs() > cfg.Z_CUT)
    # Spiral freezers are judged only while the schedule says they run (equipment state, known in advance).
    sch = pd.read_csv(cfg.OPS / "production_and_sanitation_schedule_2026-04_to_09.csv")
    prod = sch[(sch.plant == "Plant B") & (sch.activity == "Production")]
    running = pd.Series(False, index=m.index)
    spiral = m.point_id.isin(SPIRALS)
    for s0, e0 in zip(pd.to_datetime(prod.start_ts), pd.to_datetime(prod.end_ts)):
        running |= spiral & m.timestamp.between(s0, e0 - pd.Timedelta(hours=1))
    m["flag_sudden"] = ok & ~m.role.isin(["context", "compressor"]) & beyond & big & (~spiral | running)
    m["flag_food"] = m.usable & (m.role == "cold_room") & (m.value_clean > 41)
    m["flag_receiver"] = m.usable & (m.point_id == "hpr_v1_level") & (m.value_clean <= 1) & m.hour.between(6, 21)
    alerts = []
    roles = m.drop_duplicates(["plant_code", "point_id"]).set_index(["plant_code", "point_id"]).role
    for rule, col, level in [("sudden", "flag_sudden", "Watch"), ("food_safety", "flag_food", "Attention"),
                             ("receiver", "flag_receiver", "Critical")]:
        r = runs(m, col, cfg.MIN_RUN)
        if rule == "sudden" and len(r):
            need = [MIN_HOURS.get(roles.get((p, i)), 2) for p, i in zip(r.plant_code, r.point_id)]
            r = r[r.hours >= need]
        if len(r): alerts.append(r.assign(rule=rule, level=level))
    a = pd.concat(alerts, ignore_index=True)
    # Engine room far too hot is a heat risk, not just unusual.
    a.loc[(a.rule == "sudden") & a.point_id.str.contains("engine_room") & (a.peak_value >= 95), "level"] = "Attention"

    # Compressor trip with no backup (Plant B): a running machine stops and total load falls 40%+.
    ml = m[m.point_id.str.startswith("motor_load_c0") & m.usable].pivot_table(index="timestamp", columns="point_id", values="value_clean")
    tot, prev = ml.sum(axis=1), ml.shift(1)
    same_period = pd.Series(ml.index.month == 6, index=ml.index).eq(pd.Series(ml.index.month == 6, index=ml.index).shift(1))
    stopped = ((prev >= 20) & (ml <= 5)).any(axis=1)
    consecutive = (ml.index.to_series().diff() == pd.Timedelta(hours=1)) & same_period
    # No backup: either all load is gone, or the plant is still 40%+ down an hour later (not a lead/lag handover).
    all_gone = tot <= 0.1 * tot.shift(1)
    still_down = (tot <= 0.6 * tot.shift(1)) & (tot.shift(-1) <= 0.6 * tot.shift(1))
    trip = stopped & consecutive & (all_gone | still_down)
    trips = pd.DataFrame({"plant_code": "B", "point_id": "compressors", "start": trip[trip].index, "end": trip[trip].index,
                          "hours": 1, "peak_z": np.nan, "peak_value": tot[trip].values, "low_value": np.nan,
                          "rule": "comp_trip", "level": "Critical"})
    a = pd.concat([a, trips], ignore_index=True)

    # Plant-wide event: 3+ sensors flagged in the same hour.
    cnt = m[m.flag_sudden].groupby(["plant_code", "timestamp"]).point_id.nunique()
    hot = m[m.flag_food].groupby(["plant_code", "timestamp"]).point_id.nunique()
    ev = cnt[cnt >= 3].reset_index().rename(columns={"point_id": "n"})
    ev["cold_over_41"] = [hot.get((p, t), 0) for p, t in zip(ev.plant_code, ev.timestamp)]
    ev["point_id"], ev["flag"], ev["z"], ev["value_clean"] = "plant", True, np.nan, ev["n"]
    r = runs(ev, "flag", 1)
    if len(r):
        lvl = [("Attention" if (ev[(ev.plant_code == p) & ev.timestamp.between(s, e)].cold_over_41 >= 2).any() else "Watch")
               for p, s, e in zip(r.plant_code, r.start, r.end)]
        a = pd.concat([a, r.assign(rule="plant_event", level=lvl)], ignore_index=True)
    return a, m


def daily_alerts(m):
    """Slow faults from daily values."""
    out = []
    # Recurring peak rising (15-minute daily highs from the daily summary).
    d = pd.concat([pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_daily_summary.csv", low_memory=False).assign(plant_code=p) for p in cfg.PLANTS])
    d = d[(~d.is_setpoint) & (d.unit == "degF")].drop_duplicates(["plant_code", "point_id", "date"])
    bad = m[m.sensor_fault_day][["plant_code", "point_id", "date"]].drop_duplicates().assign(bad=True)
    d = d.merge(bad, on=["plant_code", "point_id", "date"], how="left")
    d = d[d.bad.isna() & d.high_clean.notna() & ~d.point_id.isin(CONTEXT)].sort_values(["plant_code", "point_id", "date"])
    train = d[d.date <= cfg.TRAIN[1]]
    share = train.groupby(["plant_code", "point_id"]).high_time.agg(lambda s: s.value_counts(normalize=True).iloc[0])
    recurring = share[share >= 0.5].index
    for (p, pid), g in d.groupby(["plant_code", "point_id"]):
        if (p, pid) not in recurring: continue
        hi, dates, buf = g.high_clean.to_numpy(), g.date.to_numpy(), []
        for i in range(len(g)):
            if len(buf) >= 10:
                w = np.array(buf[-28:]); c = np.median(w); s = max(1.4826 * np.median(np.abs(w - c)), 0.5)
                z = (hi[i] - c) / s
                if z > cfg.Z_CUT:
                    recent = hi[max(0, i - 13): i + 1]
                    slope = theilslopes(recent)[0] if len(recent) >= 3 else np.nan
                    days_to_41 = (41 - hi[i]) / slope if slope and slope > 0 and hi[i] < 41 else np.nan
                    out.append({"plant_code": p, "point_id": pid, "date": dates[i], "rule": "peak_rising", "level": "Watch",
                                "peak_value": hi[i], "peak_z": z, "detail": f"daily peak {hi[i]:.1f}F vs normal {c:.1f}F",
                                "days_to_41F": days_to_41})
                    continue                                   # do not learn from the abnormal peak
            buf.append(hi[i])
    # Recurring peak trending up: a slow return of the same nightly spike (E04 type). Theil-Sen slope over
    # the last 14 days of daily peaks >= 0.5F/day and the peak above its April-May 95th percentile.
    p95 = train.groupby(["plant_code", "point_id"]).high_clean.quantile(0.95)
    for (p, pid), g in d.groupby(["plant_code", "point_id"]):
        if (p, pid) not in recurring: continue
        hi, dates = g.high_clean.to_numpy(), g.date.to_numpy()
        for i in range(13, len(g)):
            slope = theilslopes(hi[i - 13: i + 1])[0]
            if slope >= 0.5 and hi[i] > p95[(p, pid)]:
                out.append({"plant_code": p, "point_id": pid, "date": dates[i], "rule": "peak_trend", "level": "Watch",
                            "peak_value": hi[i], "peak_z": slope, "detail": f"nightly peak rising {slope:.1f}F/day, now {hi[i]:.1f}F",
                            "days_to_41F": (41 - hi[i]) / slope if hi[i] < 41 else 0})
    # Drift against the April-May normal (EWMA of the daily mean z), both directions for levels/pressures.
    ex = pd.read_pickle(cfg.OUT / "expected_hourly.pkl")[["plant_code", "point_id", "timestamp", "fixedw_med", "fixed_sig"]]
    h = m.merge(ex, on=["plant_code", "point_id", "timestamp"], how="left")
    # Compressor readings are left out: weekly lead/lag swaps (E19) change their level by design.
    h = h[h.usable & ~h.role.isin(["context", "compressor"])]
    h["zf"] = (h.value_clean - h.fixedw_med) / h.fixed_sig
    dz = h.groupby(["plant_code", "point_id", "role", "date"]).zf.mean().reset_index()
    for (p, pid, rl), g in dz.groupby(["plant_code", "point_id", "role"]):
        g = g.sort_values("date")
        e = g.zf.ewm(alpha=0.3).mean().to_numpy()
        sig = e if rl in ("system",) else np.maximum(e, 0)
        over = np.abs(sig) > (3.5 if rl == "compressor" else 2.5)
        for i in range(1, len(g)):
            if over[i] and over[i - 1]:
                out.append({"plant_code": p, "point_id": pid, "date": g.date.iloc[i], "rule": "drift", "level": "Watch",
                            "peak_value": np.nan, "peak_z": e[i], "detail": f"daily level {e[i]:+.1f} spreads from April-May normal"})
    return pd.DataFrame(out)


def episodes_from_days(dd, gap_days=3):
    """Merge daily alerts on the same point and rule when they are at most gap_days apart."""
    if dd.empty: return dd
    dd = dd.sort_values(["plant_code", "point_id", "rule", "date"]).copy()
    dt = pd.to_datetime(dd.date)
    new = (dd[["plant_code", "point_id", "rule"]] != dd[["plant_code", "point_id", "rule"]].shift()).any(axis=1) | (dt.diff().dt.days > gap_days)
    dd["ep"] = new.cumsum()
    return dd.groupby("ep").agg(plant_code=("plant_code", "first"), point_id=("point_id", "first"), rule=("rule", "first"),
                                level=("level", "first"), start=("date", "min"), end=("date", "max"), days=("date", "nunique"),
                                peak_z=("peak_z", "max"), peak_value=("peak_value", "max"), detail=("detail", "last"),
                                days_to_41F=("days_to_41F", "min") if "days_to_41F" in dd else ("peak_z", "size")).reset_index(drop=True)


def standing_points(a):
    """A single sensor that alerted on 5 of the previous 7 days is a known, ongoing issue (standing item):
    it is listed once in the daily review instead of paging people again, and it is kept out of plant events."""
    a = a.copy()
    a["date"] = a.start.dt.normalize()
    a["standing"] = False
    pts = a[a.point_id.ne("plant") & a.point_id.ne("compressors") & a.level.ne("Critical")]
    for (p, pid), g in pts.groupby(["plant_code", "point_id"]):
        days = pd.Series(sorted(g.date.unique()))
        for i, r in g.iterrows():
            prior = ((days < r.date) & (days >= r.date - pd.Timedelta(days=7))).sum()
            if prior >= 5: a.at[i, "standing"] = True
    return a.drop(columns="date")


def merge_events(a):
    """Overlapping hourly alerts at the same plant become one event (highest level wins)."""
    rank = {"Watch": 1, "Attention": 2, "Critical": 3}
    a = a.sort_values(["plant_code", "start"]).copy()
    a["end_pad"] = a["end"] + pd.Timedelta(hours=1)
    ev_id, cur_end, cur_p, ids = 0, None, None, []
    for p, s, e in zip(a.plant_code, a.start, a.end_pad):
        if p != cur_p or s > cur_end:
            ev_id += 1; cur_end = e; cur_p = p
        else:
            cur_end = max(cur_end, e)
        ids.append(ev_id)
    a["event"] = ids
    g = a.groupby("event")
    ev = pd.DataFrame({"plant_code": g.plant_code.first(), "start": g.start.min(), "end": g.end.max(),
                       "level": g["level"].agg(lambda s: max(s, key=rank.get)), "rules": g["rule"].agg(lambda s: ",".join(sorted(set(s)))),
                       "points": g["point_id"].agg(lambda s: ",".join(sorted(set(s) - {"plant"}))), "n_alerts": g.size()}).reset_index()
    ev["date"] = ev.start.dt.strftime("%Y-%m-%d")
    return ev, a


def context(ev, daily):
    """Standing items, sanitation windows, planned firmware work (all known at the time)."""
    sch = pd.read_csv(cfg.OPS / "production_and_sanitation_schedule_2026-04_to_09.csv")
    san = sch[sch.activity == "Sanitation"].assign(plant_code=lambda s: s.plant.str[-1],
                                                   s=lambda s: pd.to_datetime(s.start_ts), e=lambda s: pd.to_datetime(s.end_ts))
    wo = pd.read_csv(cfg.OPS / "cmms_work_orders_2026-04_to_09.csv")
    planned = wo[(wo.wo_type == "PM") & wo.description.str.contains("firmware|controller", case=False, na=False)]
    planned_days = set(zip(planned.plant.str[-1], planned.scheduled))
    rc = pd.read_csv(cfg.OPS / "receiving_log_2026-04_to_09.csv")
    rc = rc[rc.temp_applicable.astype(str).str.lower() == "true"].assign(plant_code=lambda x: x.plant.str[-1],
                                                                          t=lambda x: pd.to_datetime(x.arrived_at_door))
    ev["status"] = "new"
    for i, r in ev.iterrows():
        pts = set(r.points.split(",")) if r.points else set()
        w = san[(san.plant_code == r.plant_code) & (san.s <= r.end + pd.Timedelta(hours=1)) & (san.e >= r.start)]
        if len(w) and pts and pts <= set(WASHDOWN.get(r.plant_code, [])) and r.level != "Critical":
            ev.at[i, "status"] = "explained: sanitation window"
        # A short warm-up of freezers/coolers right after a temperature-controlled delivery is receiving, not a fault.
        # Food-safety alerts (above 41F) are never explained away.
        if r.level == "Watch" and pts and all(role(r.plant_code, x, "degF") in ("freezer", "cold_room") for x in pts):
            near = rc[(rc.plant_code == r.plant_code) & rc.t.between(r.start - pd.Timedelta(hours=3), r.start + pd.Timedelta(hours=1))]
            if len(near): ev.at[i, "status"] = "explained: receiving"
        if (r.plant_code, r.date) in planned_days and r.level != "Critical":
            ev.at[i, "status"] = "explained: planned controller work"
    daily["status"] = "new"
    return ev, daily


if __name__ == "__main__":
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    a, m = hourly_alerts(m)
    a = standing_points(a)
    standing = a[a.standing]
    ev, a = merge_events(a[~a.standing])
    st = standing.assign(level=standing["level"], rules=standing.rule, points=standing.point_id, n_alerts=1,
                         date=standing.start.dt.strftime("%Y-%m-%d"), status="standing item")[["plant_code", "start", "end", "level", "rules", "points", "n_alerts", "date", "status"]]
    dd = episodes_from_days(daily_alerts(m))
    ev, dd = context(ev, dd)
    ev = pd.concat([ev, st], ignore_index=True).sort_values(["plant_code", "start"])
    ev.to_csv(cfg.OUT / "alerts_events.csv", index=False)
    dd.to_csv(cfg.OUT / "alerts_slow.csv", index=False)
    a.to_csv(cfg.OUT / "alerts_raw.csv", index=False)
    # Sensor-fault notices (low level, not real faults): one per sensor per run of bad days.
    sf = m[m.sensor_fault_day].groupby(["plant_code", "point_id"]).date.agg(["min", "max", "nunique"]).reset_index()
    sf.to_csv(cfg.OUT / "sensor_fault_notices.csv", index=False)
    print("raw hourly alerts:", len(a), "| events:", len(ev), "| slow-fault episodes:", len(dd), "| sensor-fault notices:", len(sf))
    print(ev.groupby(["plant_code", "level", "status"]).size().unstack(fill_value=0))
    print(dd.groupby(["plant_code", "rule"]).size().unstack(fill_value=0))
