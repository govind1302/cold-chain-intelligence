"""Score the Phase 3 quantile forecast and its miss explanations on a bench run (only this script reads the labels).

  python tools/score_forecast_sim.py --run open2 --out v3_2
  python tools/score_forecast_sim.py --run blind2 --out v3_2 --labels ~/cci_blind_labels/blind2_labels.csv
Run forecast.py on the run first (CCI_OUT_DIR / CCI_CLEAN_DIR / CCI_TEST_END pointed at the run).
Reports, for the scored simulated days only:
  skill      MAE of the forecast (and the raw quantile P50) against the rolling normal, copy the last day and same hour
             last week, and P10-P90 coverage before and after calibration, per
             horizon, on all hours and on hours away from any injected fault (1 day either side)
  misses     each forecast miss inside an injected fault window (same plant, one of its sensors; hours faults from 1 hour
             before to 6 hours after, days faults to 3 days after) and the reason the forecast gave it; and the misses that
             overlap no fault, by reason
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

SYS = Path(__file__).resolve().parents[1]


def split(x):
    return [p for p in str(x).replace(";", ",").split(",") if p and p != "nan"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", default="v3_2")
    ap.add_argument("--labels")
    a = ap.parse_args()
    run = SYS / "outputs" / "sim" / a.run
    out = run / a.out
    man = json.loads((run / "manifest.json").read_text())
    t0, t1 = pd.Timestamp(man["test_start"]), pd.Timestamp(man["test_end"]) + pd.Timedelta(days=1)
    lab = pd.read_csv(Path(a.labels).expanduser() if a.labels else run / "labels.csv", keep_default_na=False, na_values=[""])
    lab["s"], lab["e"] = pd.to_datetime(lab.start), pd.to_datetime(lab.end)
    pts = {p: lambda x: True for p in "ABC"}
    f = pd.read_pickle(out / "forecast_hourly.pkl")
    f = f[(f.timestamp >= t0) & (f.timestamp < t1) & f.val.notna() & f["last"].notna() & f.week.notna()].copy()
    # Hours near any injected fault (1 day either side) on its sensors (any sensor for plant-wide faults).
    f["near_fault"] = False
    for L in lab.itertuples():
        P = set(split(L.points))
        on = (f.plant_code == L.plant) & (f.timestamp >= L.s - pd.Timedelta(days=1)) & (f.timestamp <= L.e + pd.Timedelta(days=1))
        if not ({"*", "compressors"} & P): on &= f.point_id.isin(P)
        f.loc[on, "near_fault"] = True
    rows = []
    for (k, part), d in list(f.assign(part="all hours").groupby(["k", "part"])) + list(f[~f.near_fault].assign(part="away from faults").groupby(["k", "part"])):
        mae = lambda c: (d.val - d[c]).abs().mean()
        rows.append({"run": a.run, "horizon_h": 24 * k, "hours": part, "n": len(d), "MAE_rolling_normal": mae("roll_med"),
                     "MAE_copy_last_day": mae("last"), "MAE_last_week": mae("week"), "MAE_quantile_P50": mae("p50"), "MAE_forecast": mae("fc"),
                     "forecast_vs_rolling_normal_%": 100 * (1 - mae("fc") / mae("roll_med")),
                     "forecast_vs_copy_last_day_%": 100 * (1 - mae("fc") / mae("last")), "forecast_vs_last_week_%": 100 * (1 - mae("fc") / mae("week")),
                     "coverage_quantile_band_%": 100 * ((d.val >= d.p10) & (d.val <= d.p90)).mean(),
                     "coverage_forecast_band_%": 100 * ((d.val >= d.lo) & (d.val <= d.hi)).mean(),
                     "share_rolling_normal_%": 100 * (d.method == "rolling normal").mean(), "share_copy_last_day_%": 100 * (d.method == "copy last day").mean()})
    skill = pd.DataFrame(rows).round(2)
    ms = pd.read_csv(out / "forecast_misses.csv", parse_dates=["start", "end"])
    ms = ms[(ms.start >= t0) & (ms.start < t1)].copy()
    ms["fault"], ms["fault_type"], ms["should_alert"] = "", "", None
    for L in lab.itertuples():
        P = set(split(L.points))
        if L.timescale == "hours": lo, hi = L.s - pd.Timedelta(hours=1), L.e + pd.Timedelta(hours=6)
        else: lo, hi = L.s.normalize(), L.e.normalize() + pd.Timedelta(days=4)
        on = (ms.plant_code == L.plant) & (ms.start <= hi) & (ms.end >= lo) & ms.fault.eq("")
        if not ({"*", "compressors"} & P): on &= ms.point_id.isin(P)
        ms.loc[on, ["fault", "fault_type", "should_alert"]] = [L.fault_id, L.type, bool(L.should_alert)]
    inside = ms[ms.fault.ne("")]
    by_fault = inside.groupby(["should_alert", "fault_type", "reason"]).size().unstack(fill_value=0)
    outside = ms[ms.fault.eq("")].groupby(["horizon_h", "reason"]).size().unstack(fill_value=0)
    sa = lab[lab.should_alert.astype(str).eq("True")]
    seen = inside[inside.should_alert.astype(bool)].fault.nunique()
    skill.to_csv(out / "score_forecast_skill.csv", index=False)
    ms.to_csv(out / "score_forecast_misses.csv", index=False)
    pd.set_option("display.width", 230)
    print(f"run {a.run}: scored days {man['test_start']} to {man['test_end']}")
    print(skill.to_string(index=False))
    print(f"\nshould-alert faults with at least one forecast miss: {seen} of {len(sa)}")
    print("forecast misses inside injected faults, by the reason the forecast gave:"); print(by_fault.to_string())
    print("\nforecast misses outside any injected fault, by reason:"); print(outside.to_string())


if __name__ == "__main__":
    main()
