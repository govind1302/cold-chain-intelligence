"""Step 5: 24 / 48 / 72-hour forecast with P10-P90 band (client: "forecast tomorrow and explain its misses").
Phase 3 model 2, the console forecast since 2026-11-25. It replaced the next-day point forecast, which used the observed
(future) outdoor temperature.

Issue time: the end of day D (after the nightly report). Targets: every hour of D+1 (24 h), D+2 (48 h), D+3 (72 h).
Everything used is known at the end of day D:
  last        the same hour on day D (the last observed day)
  week        the same hour 7 days before the target (D+k-7 <= D)
  profile     the rolling normal for the target's hour and day type AS OF day D (expected.py's rolling median of the
              previous 20 weekdays / 8 weekend days, as it stands after day D); its spread scales everything
  level       how far day D ran from its normal (whole day, and its last 6 hours)
  schedule    production on the target hour and on the same hour of day D, sanitation on the target hour (the schedule
              is known in advance; months without a schedule are blank)
  weather     a fair stand-in, never the actual future temperature: the outdoor temperature at that hour on day D
              (persistence) and the mean for that hour over the last 7 days (climatology)
  also        hour, weekday/weekend, sensor role and unit
Quantile model: HistGradientBoosting with quantile loss, one per horizon and quantile (P10, P50, P90; 300 iterations,
learning rate 0.05, 31 leaves, seed 0), trained on April-May, predicting (value - profile) / spread; saved in
outputs/models/ and reused while the features and training months are the same (--refit forces a new fit).
Two fixes on top (both use only forecasts whose target hour is already past at the end of day D):
  method      per plant and sensor group (cold rooms, freezers, engine rooms, other rooms, system points) and horizon, the
              point forecast is whichever of quantile P50, rolling normal and copy the last day had the lowest error
              (MAE in spreads) over the group's last 14 target days with data; quantile P50 until 7 such days exist,
              and when the last day is missing
  band        the chosen point plus the quantile model's P10/P50 and P90/P50 offsets, then conformal calibration per sensor
              and horizon: widened or narrowed by the (0.8 x (n+1)/n) quantile of its band errors max(lo - y, y - hi) over
              its last 14 target days with data (at least 2 days, else unchanged), aiming at 80% inside P10-P90
Explain misses: a miss is an hour outside the band by at least the practical size of a deviation (detect.py's sizes:
cold rooms 2F, freezers 5F, engine rooms 8F, other rooms 5F; 10 psig, 5 psid, 8% level, 15% open). Consecutive miss hours of
a sensor and horizon are one miss. Each miss gets the first reason that applies: an alert on that sensor, or a compressor
trip or empty receiver at the plant up to 3 hours before (detection), a sanitation window (washdown rooms), a
temperature-controlled delivery in the 3 hours before (freezers and cold rooms reading warm only; the plants take a median
3-5 such receipts a day, so it is a weak explanation), a long dock-door opening at a door that serves the room, a
production schedule different from day D at that hour, a weather surprise (outdoor temperature 5F+ away from both
stand-ins and an "oracle" P50 fitted with the actual outdoor temperature within the practical size), else unexplained.
The oracle is used only for this explanation; it is never the forecast.
Outputs: forecast_hourly.pkl (every issue day and horizon, plus the 72 hours after the last data day), forecast_next.csv
(those 72 hours), forecast_comparison.csv, forecast_misses.csv, forecast_misses_summary.csv.
"""
import bisect
import hashlib
import pickle
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

import config as cfg
from detect import MIN_DELTA, MIN_DELTA_SYSTEM, WASHDOWN, role
from expected import rolling_profile
from ops_rules import DOOR_ROOMS

HORIZONS = [1, 2, 3]
QUANTILES = [0.1, 0.5, 0.9]
GB = dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, random_state=0)
FEATURES = ["last_z", "week_z", "dev_day_z", "dev_eve_z", "hour", "weekend", "weekday", "prod_t", "prod_d", "san_t",
            "wx_persist", "wx_clim", "role_c", "unit_c", "log_sig"]
ROLES = ["cold_room", "freezer", "engine", "room_other", "system"]
UNITS = ["degF", "psig", "psid", "pct_level", "pct_open", "pct_FLA", "cycles"]
METHODS = {"quantile P50": "q50", "rolling normal": "zero", "copy last day": "last_z"}
WINDOW_DAYS, MIN_SELECT_DAYS, MIN_CAL_DAYS, COVER = 14, 7, 2, 0.8
WX_SURPRISE = 5.0
MODEL_FILE = cfg.OUT / "models" / "forecast_models.pkl"
KEY = ["plant_code", "point_id"]


def schedule_flags(keys):
    """Production and sanitation (1/0) per plant and hour; blank in months the schedule does not cover."""
    sch = pd.read_csv(cfg.OPS / "production_and_sanitation_schedule_2026-04_to_09.csv")
    months = set(sch.date.str[:7])
    out = keys[["plant_code", "timestamp"]].drop_duplicates().copy()
    for act, col in [("Production", "prod"), ("Sanitation", "san")]:
        s = sch[sch.activity == act]
        flag = pd.Series(0.0, index=out.index)
        for p, s0, e0 in zip(s.plant.str[-1], pd.to_datetime(s.start_ts), pd.to_datetime(s.end_ts)):
            flag[(out.plant_code == p) & (out.timestamp >= s0) & (out.timestamp < e0)] = 1.0
        out[col] = flag.where(out.timestamp.dt.strftime("%Y-%m").isin(months))
    return out


def load():
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    ex = pd.read_pickle(cfg.OUT / "expected_hourly.pkl")[KEY + ["timestamp", "roll_med", "roll_sig"]]
    m = m.merge(ex, on=KEY + ["timestamp"], how="left")
    m["role"] = [role(p, i, u) for p, i, u in zip(m.plant_code, m.point_id, m.unit)]
    m = m[~m.role.isin(["context", "compressor"])].copy()
    m["d"] = pd.to_datetime(m.date)
    m["val"] = m.value_clean.where(m.usable)
    return m


def future_profile(m):
    """The rolling normal as of the last data day for the 3 days after it (expected.py's own rolling median, run with
    empty placeholder hours that are never learned from)."""
    last = m.d.max()
    base = m[m.d == last].drop_duplicates(KEY + ["hour"])[KEY + ["point", "unit", "role", "hour"]]
    ph = []
    for k in HORIZONS:
        day = last + pd.Timedelta(days=k)
        ph.append(base.assign(d=day, timestamp=day + pd.to_timedelta(base.hour, unit="h"), date=day.strftime("%Y-%m-%d"),
                              daytype="weekend" if day.dayofweek >= 5 else "weekday", value_clean=np.nan, usable=False))
    ph = pd.concat(ph, ignore_index=True)
    cols = KEY + ["hour", "daytype", "timestamp", "value_clean", "usable", "unit"]
    r = rolling_profile(pd.concat([m[cols], ph[cols]], ignore_index=True))
    r = r[r.timestamp > last + pd.Timedelta(hours=23)][KEY + ["timestamp", "roll_med", "roll_sig"]]
    return ph.merge(r, on=KEY + ["timestamp"], how="left").assign(split="future", period="future", val=np.nan, outdoor=np.nan)


def build(m):
    dz = m.assign(devz=(m.val - m.roll_med) / m.roll_sig)
    day = dz.groupby(KEY + ["d"]).agg(dev_day_z=("devz", "mean")).reset_index()
    eve = dz[dz.hour >= 18].groupby(KEY + ["d"]).agg(dev_eve_z=("devz", "mean")).reset_index()
    wx = m.drop_duplicates(["plant_code", "timestamp"])[["plant_code", "timestamp", "d", "hour", "outdoor"]].sort_values("timestamp")
    wx["wx_clim"] = wx.groupby(["plant_code", "hour"]).outdoor.transform(lambda s: s.rolling(7, min_periods=3).mean())
    vals = m[KEY + ["d", "hour", "val"]]
    prof = m[m.roll_med.notna()][KEY + ["hour", "daytype", "d", "roll_med", "roll_sig"]].sort_values("d")
    tcols = KEY + ["point", "unit", "role", "timestamp", "d", "hour", "daytype", "split", "period", "val", "outdoor"]
    fut = future_profile(m)
    rows = []
    for k in HORIZONS:
        t = m[m.usable][tcols].copy()
        t["k"], t["D"] = k, t.d - pd.Timedelta(days=k)
        # Rolling normal as of day D: the first same-day-type day after D (its median learns only from days up to D).
        t = pd.merge_asof(t.sort_values("D"), prof.rename(columns={"d": "P"}), left_on="D", right_on="P", by=KEY + ["hour", "daytype"],
                          direction="forward", allow_exact_matches=False)
        t = t[t.P <= t.d].drop(columns="P")
        f = fut[fut.d == m.d.max() + pd.Timedelta(days=k)].assign(k=k, D=m.d.max())[tcols + ["k", "D", "roll_med", "roll_sig"]]
        t = pd.concat([t, f], ignore_index=True)
        t = t.merge(vals.rename(columns={"d": "D", "val": "last"}), on=KEY + ["D", "hour"], how="left")
        t["W"] = t.d - pd.Timedelta(days=7)
        t = t.merge(vals.rename(columns={"d": "W", "val": "week"}), on=KEY + ["W", "hour"], how="left")
        t = t.merge(day.rename(columns={"d": "D"}), on=KEY + ["D"], how="left").merge(eve.rename(columns={"d": "D"}), on=KEY + ["D"], how="left")
        wd = wx.rename(columns={"d": "D", "outdoor": "wx_persist"})[["plant_code", "D", "hour", "wx_persist", "wx_clim"]]
        t = t.merge(wd, on=["plant_code", "D", "hour"], how="left")
        t["tsD"] = t.D + pd.to_timedelta(t.hour, unit="h")
        rows.append(t)
    f = pd.concat(rows, ignore_index=True)
    sched = schedule_flags(pd.concat([m[["plant_code", "timestamp"]], f[["plant_code", "timestamp"]]]))
    f = f.merge(sched.rename(columns={"prod": "prod_t", "san": "san_t"}), on=["plant_code", "timestamp"], how="left")
    f = f.merge(sched.rename(columns={"timestamp": "tsD", "prod": "prod_d"}).drop(columns="san"), on=["plant_code", "tsD"], how="left")
    f["sig"] = f.roll_sig
    f["y_z"] = (f.val - f.roll_med) / f.sig
    f["last_z"], f["week_z"] = (f["last"] - f.roll_med) / f.sig, (f.week - f.roll_med) / f.sig
    f["weekend"] = (f.daytype == "weekend").astype(int)
    f["weekday"] = f.d.dt.dayofweek
    f["role_c"] = f.role.map({r: i for i, r in enumerate(ROLES)})
    f["unit_c"] = f.unit.map({u: i for i, u in enumerate(UNITS)})
    f["log_sig"] = np.log(f.sig)
    return f[f.roll_med.notna()].reset_index(drop=True)


def models(f, refit):
    sig = hashlib.sha256(repr((FEATURES, QUANTILES, HORIZONS, GB, cfg.TRAIN, int((f.split == "train").sum()))).encode()).hexdigest()[:16]
    if not refit and MODEL_FILE.exists():
        saved = pickle.loads(MODEL_FILE.read_bytes())
        if saved["fingerprint"] == sig: return saved["models"], sig, "loaded"
    cat = [FEATURES.index(c) for c in ["role_c", "unit_c"]]
    out = {}
    for k in HORIZONS:
        tr = (f.k == k) & (f.split == "train") & f.y_z.notna()
        for q in QUANTILES:
            out[(k, q)] = HistGradientBoostingRegressor(loss="quantile", quantile=q, categorical_features=cat, **GB).fit(f.loc[tr, FEATURES], f.loc[tr, "y_z"])
        out[(k, "oracle")] = HistGradientBoostingRegressor(loss="quantile", quantile=0.5, categorical_features=cat, **GB).fit(
            f.loc[tr, FEATURES + ["outdoor"]], f.loc[tr, "y_z"])
    MODEL_FILE.parent.mkdir(exist_ok=True)
    MODEL_FILE.write_bytes(pickle.dumps({"fingerprint": sig, "models": out}))
    return out, sig, "fitted"


def predict(f, mods):
    for k in HORIZONS:
        sel = f.k == k
        q = np.sort(np.column_stack([mods[(k, q)].predict(f.loc[sel, FEATURES]) for q in QUANTILES]), axis=1)
        f.loc[sel, ["q10", "q50", "q90"]] = q
        f.loc[sel, "q50_oracle"] = mods[(k, "oracle")].predict(f.loc[sel, FEATURES + ["outdoor"]])
    for c in ["q10", "q50", "q90", "q50_oracle"]:
        f["p" + c[1:]] = f.roll_med + f.sig * f[c]
    f["zero"] = 0.0
    return f


def window_days(days, D):
    """The last WINDOW_DAYS target days with data that are on or before issue day D."""
    i = bisect.bisect_right(days, D)
    return days[max(0, i - WINDOW_DAYS): i]


def choose_method(f):
    """Per plant, sensor group and horizon: the method with the lowest recent error (spreads), known at the end of day D."""
    f["method"] = "quantile P50"
    done = f.val.notna()
    for (p, rl, k), g in f.groupby(["plant_code", "role", "k"]):
        r = g[done[g.index]]
        err = pd.DataFrame({name: (r.y_z - r[col]).abs() for name, col in METHODS.items()}).assign(d=r.d)
        daily = err.groupby("d").agg(["sum", "count"])
        days = list(daily.index)
        best = {}
        for D in sorted(g.D.unique()):
            w = window_days(days, D)
            if len(w) < MIN_SELECT_DAYS: continue
            s = daily.loc[w]
            mae = {name: s[(name, "sum")].sum() / max(s[(name, "count")].sum(), 1) for name in METHODS}
            best[D] = min(mae, key=lambda n: (round(mae[n], 6), list(METHODS).index(n)))
        f.loc[g.index, "method"] = g.D.map(best).fillna("quantile P50")
    f.loc[f.method.eq("copy last day") & f.last_z.isna(), "method"] = "quantile P50"
    col = f.method.map(METHODS)
    f["point_z"] = np.select([col == c for c in METHODS.values()], [f[c] for c in METHODS.values()])
    return f


def calibrate(f):
    """Conformal band per sensor and horizon: offsets of the quantile model around the chosen point, widened or narrowed
    by the quantile of recent band errors (target hours already past at the end of day D)."""
    f["lo_z"], f["hi_z"] = f.point_z + (f.q10 - f.q50), f.point_z + (f.q90 - f.q50)
    f["cal_z"] = 0.0
    score = np.maximum(f.lo_z - f.y_z, f.y_z - f.hi_z)
    for _, g in f.groupby(KEY + ["k"]):
        s = score[g.index]
        done = s.notna()
        by_day = {d: x.to_numpy() for d, x in s[done].groupby(g.d[done])}
        days = sorted(by_day)
        cal = {}
        for D in sorted(g.D.unique()):
            w = window_days(days, D)
            if len(w) < MIN_CAL_DAYS: continue
            e = np.concatenate([by_day[d] for d in w])
            cal[D] = np.quantile(e, min(1.0, COVER * (len(e) + 1) / len(e)), method="higher")
        f.loc[g.index, "cal_z"] = g.D.map(cal).fillna(0.0)
    f["lo_z"] = np.minimum(f.lo_z - f.cal_z, f.point_z)
    f["hi_z"] = np.maximum(f.hi_z + f.cal_z, f.point_z)
    for c in ["fc", "lo", "hi"]:
        f[c] = f.roll_med + f.sig * f[("point" if c == "fc" else c) + "_z"]
    return f


def compare(f):
    """Two sets of hours: 'with baselines' (copy last day and last week both exist, so every column compares the same hours)
    and 'all forecast hours' (every hour with a reading; the rolling normal always exists, the other baselines may not)."""
    allh = f[f.split.isin(["validate", "test"]) & f.val.notna()].copy()
    ev = allh[allh["last"].notna() & allh.week.notna()]
    rows = []
    groups = [("with baselines", x) for x in list(ev.assign(grp="ALL").groupby(["split", "k", "grp"])) + list(ev.groupby(["split", "k", "role"]))]
    groups += [("all forecast hours", x) for x in allh.assign(grp="ALL").groupby(["split", "k", "grp"])]
    for hset, ((split, k, grp), d) in groups:
        mae = lambda c: (d.val - d[c]).abs().mean()
        r = {"split": split, "hours_set": hset, "horizon_h": 24 * k, "group": grp, "hours": len(d), "days": d.d.nunique(),
             "MAE_rolling_normal": mae("roll_med"), "MAE_copy_last_day": mae("last"), "MAE_last_week": mae("week"),
             "MAE_quantile_P50": mae("p50"), "MAE_forecast": mae("fc"), "MAE_oracle_weather_P50": mae("p50_oracle"),
             "coverage_quantile_band_%": 100 * ((d.val >= d.p10) & (d.val <= d.p90)).mean(),
             "coverage_forecast_band_%": 100 * ((d.val >= d.lo) & (d.val <= d.hi)).mean(),
             "band_width_vs_quantile": ((d.hi - d.lo) / (d.p90 - d.p10)).median()}
        for name in METHODS: r[f"share_{name.replace(' ', '_')}_%"] = 100 * (d.method == name).mean()
        r["forecast_vs_rolling_normal_%"] = 100 * (1 - r["MAE_forecast"] / r["MAE_rolling_normal"])
        r["forecast_vs_copy_last_day_%"] = 100 * (1 - r["MAE_forecast"] / r["MAE_copy_last_day"])
        r["forecast_vs_last_week_%"] = 100 * (1 - r["MAE_forecast"] / r["MAE_last_week"])
        rows.append(r)
    return pd.DataFrame(rows).round(2), ev


def alerts_index():
    parts = []
    ev = pd.read_csv(cfg.OUT / "alerts_events.csv")
    parts.append(pd.DataFrame({"plant_code": ev.plant_code, "points": ev.points, "start": pd.to_datetime(ev.start), "end": pd.to_datetime(ev.end),
                               "what": ev.rules + " (" + ev.status + ")"}))
    sl = pd.read_csv(cfg.OUT / "alerts_slow.csv")
    if len(sl):
        parts.append(pd.DataFrame({"plant_code": sl.plant_code, "points": sl.point_id, "start": pd.to_datetime(sl.start),
                                   "end": pd.to_datetime(sl.end) + pd.Timedelta(hours=23), "what": sl.rule + " (" + sl.status + ")"}))
    x = pd.read_csv(cfg.OUT / "alerts_setpoint.csv")
    if len(x): parts.append(pd.DataFrame({"plant_code": x.plant_code, "points": x.points, "start": pd.to_datetime(x.start).dt.normalize(),
                                          "end": pd.to_datetime(x.end).dt.normalize() + pd.Timedelta(hours=23), "what": x.rule + " (" + x.status + ")"}))
    a = pd.concat(parts, ignore_index=True)
    # A compressor trip or an empty receiver affects every room at the plant (they warm, then recover over hours):
    # it explains misses on any sensor there, until 3 hours after it ends.
    wide = a[a.what.str.contains("comp_trip|receiver")].assign(points="*", end=lambda x: x.end + pd.Timedelta(hours=3))
    a = pd.concat([a, wide], ignore_index=True)
    a["points"] = a.points.fillna("").str.split(",")
    return a.explode("points").rename(columns={"points": "point_id"})


def explain(ev):
    size = ev.role.map(MIN_DELTA).fillna(ev.unit.map(MIN_DELTA_SYSTEM)).fillna(np.inf)
    out_band = (ev.val < ev.lo) | (ev.val > ev.hi)
    miss = ev[out_band & ((ev.val - ev.fc).abs() >= size)].copy()
    miss["size"] = size[miss.index]
    al = alerts_index()
    rc = pd.read_csv(cfg.OPS / "receiving_log_2026-04_to_09.csv")
    rc = rc[rc.temp_applicable.astype(str).str.lower() == "true"].assign(plant_code=lambda x: x.plant.str[-1], t=lambda x: pd.to_datetime(x.arrived_at_door))
    dk = pd.read_csv(cfg.OPS / "dock_door_events_2026-04_to_09.csv")
    dk = dk.assign(plant_code=dk.plant.str[-1], o=pd.to_datetime(dk.opened), c=pd.to_datetime(dk.closed))
    dk = dk[(dk.c - dk.o) > pd.Timedelta(minutes=45)]
    room_doors = {}
    for (p, door), rooms in DOOR_ROOMS.items():
        for r in rooms: room_doors.setdefault((p, r), []).append(door)
    reason, detail = [], []
    al_g = {k: g for k, g in al.groupby(["plant_code", "point_id"])}
    for r in miss.itertuples():
        t = r.timestamp
        a = pd.concat([x for x in (al_g.get((r.plant_code, r.point_id)), al_g.get((r.plant_code, "*"))) if x is not None] or [al.iloc[:0]])
        hit = a[(a.start <= t) & (a.end + pd.Timedelta(hours=1) >= t)]
        if len(hit):
            reason.append("detection alert"); detail.append("; ".join(sorted(set(hit.what)))); continue
        if r.point_id in WASHDOWN.get(r.plant_code, []) and r.san_t == 1:
            reason.append("sanitation window"); detail.append("scheduled sanitation in this hour"); continue
        if r.role in ("freezer", "cold_room") and r.val > r.hi:      # a delivery can only explain a room running warm
            near = rc[(rc.plant_code == r.plant_code) & rc.t.between(t - pd.Timedelta(hours=3), t)]
            if len(near): reason.append("delivery"); detail.append(f"temperature-controlled receipt at {near.t.max():%H:%M}"); continue
        doors = room_doors.get((r.plant_code, r.point_id), [])
        if doors:
            op = dk[(dk.plant_code == r.plant_code) & dk.door.isin(doors) & (dk.o <= t) & (dk.c >= t - pd.Timedelta(hours=1))]
            if len(op): reason.append("dock door"); detail.append(f"door {', '.join(sorted(set(op.door)))} open > 45 min"); continue
        if pd.notna(r.prod_t) and pd.notna(r.prod_d) and r.prod_t != r.prod_d:
            reason.append("schedule change"); detail.append(f"production {'on' if r.prod_t else 'off'} at this hour, {'on' if r.prod_d else 'off'} on the issue day"); continue
        far = min(abs(r.outdoor - r.wx_persist), abs(r.outdoor - (r.wx_clim if pd.notna(r.wx_clim) else r.wx_persist)))
        if far >= WX_SURPRISE and abs(r.val - r.p50_oracle) < r.size:
            reason.append("weather surprise"); detail.append(f"outdoor {r.outdoor:.0f}F vs stand-ins {r.wx_persist:.0f}F / {r.wx_clim:.0f}F"); continue
        reason.append("unexplained"); detail.append("")
    miss["reason"], miss["detail"] = reason, detail
    # One miss = consecutive miss hours of a sensor and horizon; its reason is the highest-priority reason among its hours.
    order = ["detection alert", "sanitation window", "delivery", "dock door", "schedule change", "weather surprise", "unexplained"]
    miss = miss.sort_values(KEY + ["k", "timestamp"])
    new = (miss[KEY + ["k"]] != miss[KEY + ["k"]].shift()).any(axis=1) | (miss.timestamp.diff() != pd.Timedelta(hours=1))
    miss["miss_id"] = new.cumsum()
    miss["rank"] = miss.reason.map({r: i for i, r in enumerate(order)})
    miss["err"] = miss.val - miss.fc
    eps = miss.sort_values("rank").groupby("miss_id").agg(plant_code=("plant_code", "first"), point_id=("point_id", "first"), point=("point", "first"),
                                                          horizon_h=("k", lambda x: 24 * x.iloc[0]), split=("split", "first"),
                                                          start=("timestamp", "min"), end=("timestamp", "max"), hours=("timestamp", "size"),
                                                          reason=("reason", "first"), detail=("detail", "first"))
    eps["worst_error"] = miss.groupby("miss_id").err.agg(lambda e: e.loc[e.abs().idxmax()])
    return eps.reset_index(drop=True), order


if __name__ == "__main__":
    m = load()
    f = build(m)
    mods, fp, how = models(f, "--refit" in sys.argv)
    f = calibrate(choose_method(predict(f, mods)))
    keep = KEY + ["point", "unit", "role", "timestamp", "d", "D", "k", "split", "val", "last", "week", "roll_med", "sig",
                  "p10", "p50", "p90", "p50_oracle", "method", "cal_z", "fc", "lo", "hi"]
    f[keep].to_pickle(cfg.OUT / "forecast_hourly.pkl")
    nxt = f[f.split == "future"][KEY + ["timestamp", "k", "method", "fc", "lo", "hi", "roll_med"]]
    nxt.round(2).to_csv(cfg.OUT / "forecast_next.csv", index=False)
    res, ev = compare(f)
    res.to_csv(cfg.OUT / "forecast_comparison.csv", index=False)
    eps, order = explain(ev)
    eps.to_csv(cfg.OUT / "forecast_misses.csv", index=False)
    summ = eps.groupby(["split", "horizon_h", "reason"]).size().unstack(fill_value=0).reindex(columns=order, fill_value=0)
    summ.insert(0, "misses", summ.sum(axis=1))
    summ.to_csv(cfg.OUT / "forecast_misses_summary.csv")
    pd.set_option("display.width", 260); pd.set_option("display.max_columns", 30)
    print(f"forecast models {how} (fingerprint {fp}); next 72 hours after {m.d.max():%Y-%m-%d}: {len(nxt)} sensor-hours")
    show = ["split", "hours_set", "horizon_h", "hours", "days", "MAE_rolling_normal", "MAE_copy_last_day", "MAE_last_week", "MAE_quantile_P50",
            "MAE_forecast", "forecast_vs_rolling_normal_%", "coverage_quantile_band_%", "coverage_forecast_band_%", "share_quantile_P50_%",
            "share_rolling_normal_%", "share_copy_last_day_%"]
    print(res[res.group == "ALL"][show].to_string(index=False))
    print("\nby sensor group (test, July-September, hours with baselines):")
    print(res[(res.group != "ALL") & (res.split == "test")][["horizon_h", "group", "MAE_rolling_normal", "MAE_copy_last_day", "MAE_quantile_P50",
                                                              "MAE_forecast", "coverage_forecast_band_%", "share_quantile_P50_%",
                                                              "share_rolling_normal_%", "share_copy_last_day_%"]].to_string(index=False))
    print("\nmisses (outside the band by at least the practical size; consecutive hours = one miss):"); print(summ.to_string())
