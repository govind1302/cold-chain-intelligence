"""Phase 4b: short 15-minute dips and spikes from the daily summary (information, not new alerts).

The hourly rows are snapshots, so a pressure dip or a temperature spike that lasts minutes can fall between them.
The daily summary keeps each point's 15-minute high and low with its time. For every day we look at:
  system points (pressures, levels; not compressors, whose readings swing with lead/lag by design)
      15-minute low or high beyond the expected band for that hour (|z| > 3.5) and big enough to matter
      (10 psig, 5 psid, 8% level), the same size limits the sudden-fault rule uses
  cold rooms
      15-minute high above 41F (the food-safety limit)
Each one is either already part of an alert (an existing rule fired on that sensor around that time) or, when it meets
no existing rule, information for the daily review. No new alerts are made here: one 15-minute value cannot show the
2 hours the sudden rule needs, or the client's 30 minutes above 41F.
Writes outputs/short_excursions.csv.
"""
import numpy as np
import pandas as pd

import config as cfg
from detect import MIN_DELTA_SYSTEM, role

FOOD_SAFETY_F = 41


def main():
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    exp = m.set_index(["plant_code", "point_id", "timestamp"])[["exp_med", "exp_sig", "usable", "sensor_fault_day", "value_clean"]].sort_index()
    bad_days = set(zip(m[m.sensor_fault_day].plant_code, m[m.sensor_fault_day].point_id, m[m.sensor_fault_day].date))
    ev = pd.read_csv(cfg.OUT / "alerts_events.csv", parse_dates=["start", "end"])
    rows = []
    for p in cfg.PLANTS:
        d = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_daily_summary.csv", low_memory=False)
        d = d[~d.is_setpoint & d.quality_flag.isna()].drop_duplicates(["point_id", "date"])
        d["role"] = [role(p, i, u) for i, u in zip(d.point_id, d.unit)]
        d = d[d.role.isin(["system", "cold_room"])]
        for r in d.itertuples():
            if (p, r.point_id, r.date) in bad_days: continue
            checks = [("low", r.low_clean, r.low_time), ("high", r.high_clean, r.high_time)] if r.role == "system" else [("high", r.high_clean, r.high_time)]
            for side, v, t in checks:
                if pd.isna(v) or not isinstance(t, str): continue
                ts = pd.Timestamp(f"{r.date} {t}")
                hour = ts.floor("h")
                try:
                    e = exp.loc[(p, r.point_id, hour)]
                except KeyError:
                    continue
                if pd.isna(e.exp_med) or pd.isna(e.exp_sig): continue
                z = (v - e.exp_med) / e.exp_sig
                if r.role == "system":
                    size = MIN_DELTA_SYSTEM.get(r.unit, np.inf)
                    if not (abs(z) > cfg.Z_CUT and abs(v - e.exp_med) >= size and np.sign(z) == (-1 if side == "low" else 1)): continue
                    kind = "short dip" if side == "low" else "short rise"
                else:
                    if v <= FOOD_SAFETY_F: continue
                    kind = "short spike above 41F"
                # Is it already part of an alert on this sensor (within an hour of the alert window)?
                a = ev[(ev.plant_code == p) & ev.points.fillna("").str.split(",").apply(lambda x: r.point_id in x)
                       & (ev.start - pd.Timedelta(hours=1) <= ts) & (ev.end + pd.Timedelta(hours=1) >= ts)]
                # The hourly readings either side of the 15-minute value.
                around = [exp.loc[(p, r.point_id, hour + pd.Timedelta(hours=k))].value_clean
                          if (p, r.point_id, hour + pd.Timedelta(hours=k)) in exp.index else np.nan for k in (0, 1)]
                rows.append({"plant_code": p, "date": r.date, "point_id": r.point_id, "point": r.point, "unit": r.unit,
                             "kind": kind, "side": side, "value": v, "time": t, "expected": e.exp_med, "z": round(z, 1),
                             "hourly_before": around[0], "hourly_after": around[1],
                             "status": "part of an alert" if len(a) else "information",
                             "alert": ";".join(sorted(set(a.rules))) if len(a) else ""})
    out = pd.DataFrame(rows)
    out.to_csv(cfg.OUT / "short_excursions.csv", index=False)
    pd.set_option("display.width", 220)
    print(f"short 15-minute excursions: {len(out)}; by kind and status:")
    print(out.groupby(["kind", "status"]).size().unstack(fill_value=0).to_string())
    june = out[out.date.str.startswith("2026-06") & (out.status == "information")]
    print(f"\nreal June, information only ({len(june)}):")
    print(june[["plant_code", "date", "point", "kind", "value", "time", "expected", "hourly_before", "hourly_after"]].round(1).to_string(index=False))
    # Checks against values the client reviews quote.
    for p, day, pid, side, want in [("A", "2026-06-01", "v4_pump_op_pressure", "low", 7.58), ("A", "2026-06-04", "v4_pump_op_pressure", "low", 5.78),
                                    ("C", "2026-06-02", "front_middle_cooler", "high", 43.1)]:
        x = out[(out.plant_code == p) & (out.date == day) & (out.point_id == pid) & (out.side == side)]
        print(f"check {p} {day} {pid} 15-min {side}: {x.value.iloc[0] if len(x) else 'not found'} (expected about {want})")


if __name__ == "__main__":
    main()
