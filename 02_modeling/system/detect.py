"""Steps 2-4: turn expected values into alerts for all three plants.

Rules (client alert levels: Watch, Attention, Critical):
  sudden      a sensor stays beyond its expected band (|z| > 3.5) for 2+ hours            -> Watch
  food_safety a cold room reads above 41F for 2+ hours in a row                          -> Attention
  receiver    Plant A receiver at 1% or less for 2+ hours during production (6am-10pm)    -> Critical
  comp_trip   a running compressor stops and total plant load drops 40%+ (no backup)      -> Critical
  plant_event 3+ sensors beyond band in the same hours become one event                  -> Watch,
              (needs 2+ hours), or Attention if 2+ cold rooms are above 41F or 3+ cold rooms are beyond band, for 2+ hours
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
# Production-cycled equipment: its temperature follows the production schedule, so it is judged only in the state in
# which it should be steady. Spiral freezers: while production runs (they sit warm when off). Plant C blast freezer:
# while production is OFF (it holds near -8F; during production warm product is loaded in batches, mean +6F, wide swings).
# The schedule is known in advance. Months without a schedule (June) cannot be judged for these points.
CYCLED = {("B", "sf_1_spiral_freezer_1"): "running", ("B", "sf_2_spiral_freezer_2"): "running", ("C", "blast_freezer_temp"): "idle"}
CYCLED_MIN_HOURS = 6   # a day needs this many judged hours before its daily level is compared (drift)
# A deviation must also be big enough to matter on the floor, and last long enough.
MIN_DELTA = {"cold_room": 2.0, "freezer": 5.0, "engine": 8.0, "room_other": 5.0}
MIN_DELTA_SYSTEM = {"psig": 10.0, "psid": 5.0, "pct_level": 8.0, "pct_open": 15.0}
MIN_HOURS = {"cold_room": 2, "system": 2, "freezer": 3, "engine": 3, "room_other": 3}
MANY_COLD_ROOMS = 3   # "several cold rooms off normal at once" (client deck: Attention for many rooms at once)
# Every rule needs 2 hours in a row (cfg.MIN_RUN), with one exception: a compressor trip with ALL load gone can last
# less than two hourly rows. E14 (08-19 power blip at 14:05, compressors back by 15:20) shows total load 0 in the 15:00
# row only. With TRIP_MIN_HOURS = 2 the "all load gone" path also needs the next hour still 40%+ down (E14 is then missed).
TRIP_MIN_HOURS = int(__import__("os").environ.get("CCI_TRIP_MIN_HOURS", 1))
# Standing items re-notify ("getting worse") when, against the worst day of the previous 7 days with data on that sensor
# and rule, today's hours beyond the limit, or its peak, at least double and rise by 3 or more (as the ammonia rule).
WORSE_FACTOR, WORSE_STEP = 2.0, 3.0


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


def judged_state(m):
    """True where a reading can be judged: always for normal points; for production-cycled points only in their steady
    state according to the production schedule, and never in months the schedule does not cover."""
    sch = pd.read_csv(cfg.OPS / "production_and_sanitation_schedule_2026-04_to_09.csv")
    months = set(sch.date.str[:7])
    out = pd.Series(True, index=m.index)
    for (p, pid), state in CYCLED.items():
        sel = (m.plant_code == p) & (m.point_id == pid)
        if not sel.any(): continue
        ts = m.loc[sel, "timestamp"]
        run = pd.Series(False, index=ts.index)
        prod = sch[(sch.plant == f"Plant {p}") & (sch.activity == "Production")]
        for s0, e0 in zip(pd.to_datetime(prod.start_ts), pd.to_datetime(prod.end_ts)):
            run |= ts.between(s0, e0 - pd.Timedelta(hours=1))
        known = m.loc[sel, "date"].str[:7].isin(months)
        out[sel] = known & (run if state == "running" else ~run)
    return out


def hourly_alerts(m):
    m = m.copy()
    m["role"] = [role(p, i, u) for p, i, u in zip(m.plant_code, m.point_id, m.unit)]
    ok = m.usable & m.z.notna()
    warm_side = m.role.isin(["cold_room", "freezer", "engine", "room_other"])
    delta = m.role.map(MIN_DELTA).fillna(m.unit.map(MIN_DELTA_SYSTEM)).fillna(np.inf)
    dev = m.value_clean - m.exp_med
    big = np.where(warm_side, dev >= delta, dev.abs() >= delta)
    beyond = np.where(warm_side, m.z > cfg.Z_CUT, m.z.abs() > cfg.Z_CUT)
    # Production-cycled equipment (spirals, blast freezer) is judged only in its steady state (see CYCLED).
    m["judged"] = judged_state(m)
    m["flag_sudden"] = ok & ~m.role.isin(["context", "compressor"]) & beyond & big & m.judged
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
    trip = stopped & consecutive & ((all_gone if TRIP_MIN_HOURS < 2 else all_gone & still_down) | still_down)
    trips = pd.DataFrame({"plant_code": "B", "point_id": "compressors", "start": trip[trip].index, "end": trip[trip].index,
                          "hours": 1, "peak_z": np.nan, "peak_value": tot[trip].values, "low_value": np.nan,
                          "rule": "comp_trip", "level": "Critical"})
    a = pd.concat([a, trips], ignore_index=True)

    # Plant-wide event: 3+ sensors flagged in the same hour.
    cnt = m[m.flag_sudden].groupby(["plant_code", "timestamp"]).point_id.nunique()
    hot = m[m.flag_food].groupby(["plant_code", "timestamp"]).point_id.nunique()
    cold_off = m[m.flag_sudden & (m.role == "cold_room")].groupby(["plant_code", "timestamp"]).point_id.nunique()
    ev = cnt[cnt >= 3].reset_index().rename(columns={"point_id": "n"})
    ev["cold_over_41"] = [hot.get((p, t), 0) for p, t in zip(ev.plant_code, ev.timestamp)]
    ev["cold_off_normal"] = [cold_off.get((p, t), 0) for p, t in zip(ev.plant_code, ev.timestamp)]
    ev["point_id"], ev["flag"], ev["z"], ev["value_clean"] = "plant", True, np.nan, ev["n"]
    r = runs(ev, "flag", cfg.MIN_RUN)          # a plant event needs 3+ sensors off normal for 2+ hours in a row
    if len(r):
        # Client deck: Attention for "many rooms at once": 2+ cold rooms above 41F, or 3+ cold rooms beyond their
        # expected band, in each of 2+ hours in a row (2 hours like every other rule; a one-hour blip stays Watch).
        def two_hours(flag):
            f = flag.copy()
            return bool((f & f.shift(1, freq="h").reindex(f.index, fill_value=False)).any())
        lvl = [("Attention" if two_hours(w.set_index("timestamp").cold_over_41 >= 2) or two_hours(w.set_index("timestamp").cold_off_normal >= MANY_COLD_ROOMS)
                else "Watch")
               for w in (ev[(ev.plant_code == p) & ev.timestamp.between(s, e)] for p, s, e in zip(r.plant_code, r.start, r.end))]
        a = pd.concat([a, r.assign(rule="plant_event", level=lvl)], ignore_index=True)
    return a, m


def sanitation_windows():
    """Scheduled sanitation windows per plant (known in advance)."""
    sch = pd.read_csv(cfg.OPS / "production_and_sanitation_schedule_2026-04_to_09.csv")
    return sch[sch.activity == "Sanitation"].assign(plant_code=lambda s: s.plant.str[-1],
                                                    s=lambda s: pd.to_datetime(s.start_ts), e=lambda s: pd.to_datetime(s.end_ts))


def in_sanitation(san, plant, start, end):
    """True when start..end (the hour of end included) overlaps one of the plant's sanitation windows."""
    return bool(((san.plant_code == plant) & (san.s <= end + pd.Timedelta(hours=1)) & (san.e >= start)).any())


def daily_alerts(m):
    """Slow faults from daily values."""
    out = []
    # v3.1/v3.2: a washdown room's daily peak that falls in a sanitation window (the windows the hourly rules use) is the
    # washdown: its one-night peak_rising alert is shown as explained and does not notify. The 14-night peak_trend still
    # notifies (v3.2): a rise over 14 nights is not one washdown. Learning is unchanged.
    san = sanitation_windows()
    washed = lambda p, pid, date, t: pid in WASHDOWN.get(p, []) and in_sanitation(san, p, pd.Timestamp(f"{date} {t}"), pd.Timestamp(f"{date} {t}"))
    status = lambda p, pid, date, t: "explained: sanitation window" if washed(p, pid, date, t) else "new"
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
        if (p, pid) not in recurring or (p, pid) in CYCLED: continue     # a cycled point's daily peak is its loading peak
        hi, dates, times, buf, pending = g.high_clean.to_numpy(), g.date.to_numpy(), g.high_time.to_numpy(), [], []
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
                                "days_to_41F": days_to_41, "status": status(p, pid, dates[i], times[i])})
                    # Do not learn from the abnormal peak, unless abnormal peaks have lasted REBASE_AFTER days in a row:
                    # then they are the new normal and are learned at once (v3.3 candidate; v3.2 never re-learned, so
                    # one lasting change kept the normal stuck, e.g. the QFM peak normal at 22.6F through July).
                    pending.append(hi[i])
                    if len(pending) >= cfg.REBASE_AFTER:
                        buf.extend(pending); pending = []
                    continue
            buf.append(hi[i]); pending = []
    # Recurring peak trending up: a slow return of the same nightly spike (E04 type). Theil-Sen slope over
    # the last 14 days of daily peaks >= 0.5F/day and the peak above its April-May 95th percentile.
    p95 = train.groupby(["plant_code", "point_id"]).high_clean.quantile(0.95)
    for (p, pid), g in d.groupby(["plant_code", "point_id"]):
        if (p, pid) not in recurring or (p, pid) in CYCLED: continue
        hi, dates, times = g.high_clean.to_numpy(), g.date.to_numpy(), g.high_time.to_numpy()
        for i in range(13, len(g)):
            slope = theilslopes(hi[i - 13: i + 1])[0]
            if slope >= 0.5 and hi[i] > p95[(p, pid)]:
                out.append({"plant_code": p, "point_id": pid, "date": dates[i], "rule": "peak_trend", "level": "Watch",
                            "peak_value": hi[i], "peak_z": slope, "detail": f"nightly peak rising {slope:.1f}F/day, now {hi[i]:.1f}F",
                            "days_to_41F": (41 - hi[i]) / slope if hi[i] < 41 else 0, "status": "new"})
    # Drift against the April-May normal (EWMA of the daily mean z), both directions for levels/pressures.
    ex = pd.read_pickle(cfg.OUT / "expected_hourly.pkl")[["plant_code", "point_id", "timestamp", "fixedw_med", "fixed_sig"]]
    h = m.merge(ex, on=["plant_code", "point_id", "timestamp"], how="left")
    # Compressor readings are left out: weekly lead/lag swaps (E19) change their level by design.
    h = h[h.usable & ~h.role.isin(["context", "compressor"]) & h.judged]   # cycled points: steady-state hours only
    h["zf"] = (h.value_clean - h.fixedw_med) / h.fixed_sig
    dz = h.groupby(["plant_code", "point_id", "role", "date"]).zf.agg(["mean", "size"]).reset_index().rename(columns={"mean": "zf"})
    cyc = pd.Series([(p, i) in CYCLED for p, i in zip(dz.plant_code, dz.point_id)], index=dz.index)
    dz = dz[~cyc | (dz["size"] >= CYCLED_MIN_HOURS)].drop(columns="size")
    for (p, pid, rl), g in dz.groupby(["plant_code", "point_id", "role"]):
        g = g.sort_values("date")
        e = g.zf.ewm(alpha=0.3).mean().to_numpy()
        sig = e if rl in ("system",) else np.maximum(e, 0)
        over = np.abs(sig) > (3.5 if rl == "compressor" else 2.5)
        for i in range(1, len(g)):
            if over[i] and over[i - 1]:
                out.append({"plant_code": p, "point_id": pid, "date": g.date.iloc[i], "rule": "drift", "level": "Watch",
                            "peak_value": np.nan, "peak_z": e[i], "detail": f"daily level {e[i]:+.1f} spreads from April-May normal",
                            "status": "new"})
    return pd.DataFrame(out)


def episodes_from_days(dd, gap_days=3):
    """Merge daily alerts on the same point, rule and status when they are at most gap_days apart."""
    if dd.empty: return dd
    key = ["plant_code", "point_id", "rule", "status"]
    dd = dd.sort_values(key + ["date"]).copy()
    dt = pd.to_datetime(dd.date)
    new = (dd[key] != dd[key].shift()).any(axis=1) | (dt.diff().dt.days > gap_days)
    dd["ep"] = new.cumsum()
    return dd.groupby("ep").agg(plant_code=("plant_code", "first"), point_id=("point_id", "first"), rule=("rule", "first"),
                                status=("status", "first"),
                                level=("level", "first"), start=("date", "min"), end=("date", "max"), days=("date", "nunique"),
                                peak_z=("peak_z", "max"), peak_value=("peak_value", "max"), detail=("detail", "last"),
                                days_to_41F=("days_to_41F", "min") if "days_to_41F" in dd else ("peak_z", "size")).reset_index(drop=True)


def standing_points(a, data_days):
    """A single sensor that alerted on 5 of the previous 7 days WITH DATA for that sensor is a known, ongoing issue
    (standing item): it is listed once in the daily review instead of paging people again, and kept out of plant events.
    Days with no data are skipped, not counted as quiet days (June has only 8 days of data).
    A standing item is re-notified ("getting worse") when it clearly grows: against the worst day of the same sensor and
    rule in those previous 7 data days, today's hours beyond the limit, or its peak (degrees above 41F for food safety,
    z for other rules), at least double and rise by 3 or more. It needs a same-rule alert in those 7 data days to compare
    with, and re-notifies once per sensor, rule and day."""
    a = a.copy()
    a["date"] = a.start.dt.normalize()
    a["standing"], a["worse"], a["worse_why"] = False, False, ""
    pts = a[a.point_id.ne("plant") & a.point_id.ne("compressors") & a.level.ne("Critical")]
    size = lambda x: (x.peak_value - 41) if x.rule == "food_safety" else x.peak_z
    for (p, pid), g in pts.groupby(["plant_code", "point_id"]):
        alert_days = set(g.date)
        days = data_days.get((p, pid), [])
        daily = g.groupby(["rule", "date"]).apply(lambda x: pd.Series({"hours": x.hours.sum(), "peak": max(size(r) for r in x.itertuples())}))
        for i, r in g.iterrows():
            prev = [d for d in days if d < r.date][-7:]
            if sum(d in alert_days for d in prev) < 5: continue
            a.at[i, "standing"] = True
            ref = daily.loc[r.rule] if r.rule in daily.index.get_level_values(0) else pd.DataFrame(columns=["hours", "peak"])
            ref = ref[ref.index.isin(prev)]
            if ref.empty: continue                                    # nothing of the same rule to compare with
            if a.loc[g.index][(g.rule == r.rule) & (g.date == r.date)].worse.any(): continue   # once per sensor, rule and day
            h0, p0 = ref.hours.max(), ref.peak.max()
            h1, p1 = daily.loc[(r.rule, r.date)]
            why = []
            if h1 >= WORSE_FACTOR * h0 and h1 - h0 >= WORSE_STEP: why.append(f"{h1:g} hours vs at most {h0:g} on the previous 7 data days")
            if p1 >= WORSE_FACTOR * max(p0, 0) and p1 - p0 >= WORSE_STEP:
                why.append(("peak " + (f"{p1 + 41:.1f}F vs at most {p0 + 41:.1f}F" if r.rule == "food_safety" else f"z {p1:.1f} vs at most {p0:.1f}")))
            if why: a.at[i, "worse"], a.at[i, "worse_why"] = True, "; ".join(why)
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
    san = sanitation_windows()
    wo = pd.read_csv(cfg.OPS / "cmms_work_orders_2026-04_to_09.csv")
    planned = wo[(wo.wo_type == "PM") & wo.description.str.contains("firmware|controller", case=False, na=False)]
    planned_days = set(zip(planned.plant.str[-1], planned.scheduled))
    rc = pd.read_csv(cfg.OPS / "receiving_log_2026-04_to_09.csv")
    rc = rc[rc.temp_applicable.astype(str).str.lower() == "true"].assign(plant_code=lambda x: x.plant.str[-1],
                                                                          t=lambda x: pd.to_datetime(x.arrived_at_door))
    ev["status"] = "new"
    for i, r in ev.iterrows():
        pts = set(r.points.split(",")) if r.points else set()
        if in_sanitation(san, r.plant_code, r.start, r.end) and pts and pts <= set(WASHDOWN.get(r.plant_code, [])) and r.level != "Critical":
            ev.at[i, "status"] = "explained: sanitation window"
        # A short warm-up of freezers/coolers right after a temperature-controlled delivery is receiving, not a fault.
        # Food-safety alerts (above 41F) are never explained away.
        if r.level == "Watch" and pts and all(role(r.plant_code, x, "degF") in ("freezer", "cold_room") for x in pts):
            near = rc[(rc.plant_code == r.plant_code) & rc.t.between(r.start - pd.Timedelta(hours=3), r.start + pd.Timedelta(hours=1))]
            if len(near): ev.at[i, "status"] = "explained: receiving"
        if (r.plant_code, r.date) in planned_days and r.level != "Critical":
            ev.at[i, "status"] = "explained: planned controller work"
    if "status" not in daily: daily["status"] = "new"          # daily alerts carry their own status (v3.1)
    return ev, daily


if __name__ == "__main__":
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    a, m = hourly_alerts(m)
    data_days = {k: sorted(pd.to_datetime(v)) for k, v in m[m.usable].groupby(["plant_code", "point_id"]).date.unique().items()}
    a = standing_points(a, data_days)
    standing = a[a.standing]
    ev, a = merge_events(a[~a.standing])
    cols = ["plant_code", "start", "end", "level", "rules", "points", "n_alerts", "date", "status", "detail"]
    st = standing.assign(rules=standing.rule, points=standing.point_id, n_alerts=1, date=standing.start.dt.strftime("%Y-%m-%d"),
                         status=np.where(standing.worse, "getting worse", "standing item"),
                         detail=np.where(standing.worse, "standing item getting worse: " + standing.worse_why, ""))[cols]
    dd = episodes_from_days(daily_alerts(m))
    ev, dd = context(ev, dd)
    ev = pd.concat([ev, st], ignore_index=True).sort_values(["plant_code", "start"])
    ev.to_csv(cfg.OUT / "alerts_events.csv", index=False)
    dd.to_csv(cfg.OUT / "alerts_slow.csv", index=False)
    a.to_csv(cfg.OUT / "alerts_raw.csv", index=False)
    # Sensor-fault notices (low level, not real faults): one per sensor per run of bad days.
    sf = m[m.sensor_fault_day].groupby(["plant_code", "point_id"]).date.agg(["min", "max", "nunique"]).reset_index()
    sf.to_csv(cfg.OUT / "sensor_fault_notices.csv", index=False)
    print("raw hourly alerts:", len(a), "| events:", len(ev), "| slow-fault episodes:", len(dd), "| sensor-fault notices:", len(sf),
          "| standing items getting worse:", int((ev.status == "getting worse").sum()), f"| trip min hours: {TRIP_MIN_HOURS}")
    print(ev.groupby(["plant_code", "level", "status"]).size().unstack(fill_value=0))
    print(dd.groupby(["plant_code", "rule"]).size().unstack(fill_value=0))
