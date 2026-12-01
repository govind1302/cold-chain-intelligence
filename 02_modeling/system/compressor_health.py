"""Compressor-aware health check for Plant B (E16 oil, E18 bearing type). Phase 3 model 1, a detection rule since v3.2.

Why: the frozen rules leave compressor readings out of drift, because the weekly C-1/C-2 lead/lag swap (E19) changes
their level by design (the idle machine reads 0% load and low oil pressure). A slow compressor fault is therefore never
seen. This model compares each machine only with itself, only while it runs, and at the same operating point:
  running hour   motor load > 5% FLA in this hour and the hour before (start-up hours left out); usable readings only
  operating point slide valve (capacity), suction pressure and discharge pressure (lift) of the same machine
  normal         for each machine and health reading, a Huber regression on its own April-May running hours
  daily value    the mean residual over the day's running hours (days with 6+ running hours only); z against the median
                 and MAD of the April-May daily values
  slow fault     EWMA (alpha 0.3, over running days only, so lag weeks are skipped, not compared) beyond 3.5 in the
                 failure direction AND at least the practical size, on 2 running days in a row -> Watch (comp_health)
Health readings and failure direction (decided from the failure modes, not from the July-September results):
  motor_load +       more power for the same work: bearing or mechanical wear (E18 type)
  oil_pump_pres -    oil pressure low for the discharge pressure: oil loss, pump wear, a clogged filter
  filter_diff_pres + oil filter clogging
  oil_temp +, oil_sep_temp +   oil running hot for the load: low oil charge or poor oil cooling (E16 type)
Discharge temperature is not a health reading here: it follows the condensing conditions and the lead/lag duty.
Practical size (EWMA deviation): motor load 2% FLA, oil pressure 5 psi, filter 1 psid, oil temperatures 2F.
Not judged: months outside the training period's source (real June: 8 days, a different operating point, e.g. C-03 oil
at 146F against 112F in April-May; no June normal can be learned), machines with fewer than 10 April-May running days
(C-04, the standby booster). One problem, one notification: alert days on the same reading merge when at most 7 days
apart (a lag week), and a new episode within 14 days of the last is a standing item.
Inputs: controller readings only (expected_final.pkl). Output: alerts_compressor.csv (+ compressor_health_daily.csv).
"""
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import HuberRegressor

import config as cfg
from alert_utils import finish

PLANT = "B"
MACHINES = ["c01", "c02", "c03", "c04"]
NAMES = {"c01": "C-01", "c02": "C-02", "c03": "C-03", "c04": "C-04"}
DRIVERS = ["slide_valve", "suction_pres", "discharge_pres"]
HEALTH = {"motor_load": (+1, 2.0, "% FLA", "motor load", "bearing or mechanical wear (more power for the same work)"),
          "oil_pump_pres": (-1, 5.0, " psi", "oil pump pressure", "oil loss, oil pump wear or a clogged oil filter"),
          "filter_diff_pres": (+1, 1.0, " psid", "oil filter differential pressure", "oil filter clogging"),
          "oil_temp": (+1, 2.0, "F", "oil temperature", "low oil charge or poor oil cooling"),
          "oil_sep_temp": (+1, 2.0, "F", "oil separator temperature", "low oil charge or poor oil cooling")}
RUN_LOAD, MIN_RUN_HOURS, MIN_TRAIN_DAYS = 5.0, 6, 10
ALPHA, Z_LIM, DAYS_IN_ROW, GAP_DAYS, STANDING_DAYS = 0.3, 3.5, 2, 7, 14


def daily_residuals(m):
    b = m[(m.plant_code == PLANT) & m.point_id.str.contains(r"_c0[1-4]$")]
    w = b[b.usable].pivot_table(index="timestamp", columns="point_id", values="value_clean")
    period = b.drop_duplicates("timestamp").set_index("timestamp").period.reindex(w.index)
    train_period = set(m[m.split == "train"].period)
    consecutive = pd.Series(w.index, index=w.index).diff().eq(pd.Timedelta(hours=1))
    rows = []
    for c in MACHINES:
        load = w.get(f"motor_load_{c}")
        if load is None: continue
        run = (load > RUN_LOAD) & (load.shift(1) > RUN_LOAD) & consecutive
        X = w[[f"{d}_{c}" for d in DRIVERS]]
        for h, (sign, size, unit, label, cause) in HEALTH.items():
            y = w.get(f"{h}_{c}")
            if y is None: continue
            ok = run & X.notna().all(axis=1) & y.notna()
            tr = ok & (w.index <= pd.Timestamp(cfg.TRAIN[1]) + pd.Timedelta(hours=23))
            n_hours = ok.groupby(w.index.date).sum()
            train_days = int((n_hours[n_hours.index <= pd.Timestamp(cfg.TRAIN[1]).date()] >= MIN_RUN_HOURS).sum())
            if train_days < MIN_TRAIN_DAYS: continue                       # not enough running days to learn a normal
            mu, sd = X[tr].mean(), X[tr].std().replace(0, 1)
            fit = HuberRegressor(max_iter=1000).fit(((X[tr] - mu) / sd).to_numpy(), y[tr].to_numpy())
            res = pd.Series(np.nan, index=w.index)
            res[ok] = y[ok] - fit.predict(((X[ok] - mu) / sd).to_numpy())
            d = pd.DataFrame({"res": res[ok], "date": w.index[ok].strftime("%Y-%m-%d"), "period": period[ok]})
            d = d.groupby("date").agg(res=("res", "mean"), hours=("res", "size"), period=("period", "first")).reset_index()
            d = d[d.hours >= MIN_RUN_HOURS]
            base = d[d.date <= cfg.TRAIN[1]].res
            med, sig = base.median(), max(1.4826 * (base - base.median()).abs().median(), 1e-3)
            d = d[d.period.isin(train_period)].copy()                       # real June is not judged (see above)
            d["dev"] = d.res - med
            d["z"] = d.dev / sig
            d["ewma_z"] = d.z.ewm(alpha=ALPHA).mean()
            d["ewma_dev"] = d.dev.ewm(alpha=ALPHA).mean()
            d["over"] = (sign * d.ewma_z > Z_LIM) & (sign * d.ewma_dev >= size)
            d["alert"] = d.over & d.over.shift(1, fill_value=False)
            rows.append(d.assign(machine=c, reading=h, point_id=f"{h}_{c}", sign=sign, sigma=sig, train_days=train_days))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def episodes(daily):
    out, last_end = [], {}
    for pid, g in daily[daily.alert].groupby("point_id"):
        g = g.sort_values("date")
        dt = pd.to_datetime(g.date)
        g = g.assign(ep=(dt.diff().dt.days > GAP_DAYS).cumsum())
        for _, e in g.groupby("ep"):
            c, h = e.machine.iloc[0], e.reading.iloc[0]
            sign, size, unit, label, cause = HEALTH[h]
            s, t = pd.Timestamp(e.date.iloc[0]), pd.Timestamp(e.date.iloc[-1])
            prev = last_end.get(pid)
            standing = prev is not None and (s - prev).days <= STANDING_DAYS
            last_end[pid] = t
            worst = e.loc[(sign * e.ewma_dev).idxmax()]
            out.append({"plant_code": PLANT, "start": s, "end": t + pd.Timedelta(hours=23), "level": "Watch", "rule": "comp_health",
                        "points": pid, "status": "standing item" if standing else "new", "family": "controller",
                        "title": f"{NAMES[c]} {label} {'above' if sign > 0 else 'below'} its normal for the same load",
                        "detail": (f"{NAMES[c]} {label} {worst.ewma_dev:+.1f}{unit} against its April-May normal at the same slide valve and "
                                   f"pressures (EWMA z {worst.ewma_z:+.1f}) on {worst.date}; {len(e)} running days in this episode"),
                        "what_to_check": f"possible {cause}; compare with the oil sample and field rounds", "owner_role": "Refrigeration technician",
                        "peak_value": worst.ewma_dev})
    return finish(out)


if __name__ == "__main__":
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    daily = daily_residuals(m)
    daily.to_csv(cfg.OUT / "compressor_health_daily.csv", index=False)
    a = episodes(daily)
    a.to_csv(cfg.OUT / "alerts_compressor.csv", index=False)
    judged = daily.groupby(["machine", "reading"]).agg(days=("date", "size"), train_days=("train_days", "first"),
                                                       sigma=("sigma", "first")).reset_index()
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 140)
    print("judged machine x reading (running days with 6+ hours):"); print(judged.to_string(index=False))
    print(f"\ncompressor health alerts: {len(a)} ({int((a.status == 'new').sum()) if len(a) else 0} new)")
    if len(a): print(a[["start", "end", "points", "status", "detail"]].to_string(index=False))
    sys.exit(0)
