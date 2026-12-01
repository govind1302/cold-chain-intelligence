"""Step 1c: pick the expected-value version, add a cold-start fallback, and sanity-check on known days."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import config as cfg

m = pd.read_pickle(cfg.OUT / "expected_hourly.pkl")

# Chosen: rolling + weather (best overall error on June and July-September, and it follows the client's
# "rolling median and spread per hour"). Until 5 past same-type days exist, fall back to the fixed version.
m["exp_med"] = m["rollw_med"].fillna(m["fixedw_med"])
m["exp_sig"] = m["rollw_sig"].fillna(m["fixed_sig"])
m["exp_source"] = np.where(m["rollw_med"].notna(), "rolling+weather", "fixed (cold start)")
m["z"] = (m["value_clean"] - m["exp_med"]) / m["exp_sig"]

print("rows with an expected value:", f"{m.exp_med.notna().mean():.2%}", "| cold-start rows:", int((m.exp_source == "fixed (cold start)").sum()))

# Sanity checks on days we know.
def show(p, pid, day, hours):
    d = m[(m.plant_code == p) & (m.point_id == pid) & (m.date == day) & m.hour.isin(hours)]
    return d[["hour", "value_clean", "exp_med", "exp_sig", "z"]].round(2).to_string(index=False)

print("\nPlant A receiver, June 9, 8-14h (expect big negative z at 9-13h):\n", show("A", "hpr_v1_level", "2026-06-09", range(8, 15)))
print("\nPlant A UC-5 Ready To Eat, June 9, 9-12h (expect big positive z):\n", show("A", "uc_5_ready_to_eat", "2026-06-09", range(9, 13)))
eng = m[(m.plant_code == "A") & (m.point_id == "uc_1_engine_room") & m.date.between("2026-08-05", "2026-08-30") & m.usable]
print("\nPlant A engine room, daily mean z in August (fan failing 08-09..08-26):")
print(eng.groupby("date").z.mean().round(1).iloc[::3].to_string())

keep = ["plant", "plant_code", "point_id", "point", "unit", "timestamp", "date", "hour", "daytype", "period", "split",
        "value_clean", "quality_flag", "sensor_fault_day", "usable", "outdoor", "exp_med", "exp_sig", "exp_source", "z"]
m[keep].to_pickle(cfg.OUT / "expected_final.pkl")

# Chart: June 9, Plant A, actual vs expected band.
fig, axes = plt.subplots(1, 3, figsize=(15, 3.8))
for ax, (pid, title) in zip(axes, [("hpr_v1_level", "Receiver level (%)"), ("discharge_pressure", "Discharge pressure (psig)"),
                                   ("uc_5_ready_to_eat", "UC-5 Ready To Eat (F)")]):
    d = m[(m.plant_code == "A") & (m.point_id == pid) & (m.date == "2026-06-09")].sort_values("hour")
    ax.fill_between(d.hour, d.exp_med - cfg.Z_CUT * d.exp_sig, d.exp_med + cfg.Z_CUT * d.exp_sig, color="#457B9D", alpha=0.2, label="expected band")
    ax.plot(d.hour, d.exp_med, color="#457B9D", lw=1.2, label="expected")
    ax.plot(d.hour, d.value_clean, color="#C1121F", lw=2, label="actual")
    ax.set_title(title, fontsize=11); ax.set_xlabel("hour, June 9 (real)")
axes[0].legend(fontsize=8)
fig.suptitle("Step 1 check: rolling + weather expected value vs actual, Plant A, June 9", fontsize=12)
fig.tight_layout(); fig.savefig(cfg.OUT / "step1_june9_check.png", dpi=110)
print("\nsaved outputs/expected_final.pkl and outputs/step1_june9_check.png")
