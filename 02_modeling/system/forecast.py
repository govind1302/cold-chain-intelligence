"""Step 5: next-day hourly forecast (client: "forecast tomorrow and explain its misses").

Compared on the same hours, learning only from April-May:
  naive     the same hour yesterday ("copy yesterday", the baseline to beat by 15%+)
  profile   the rolling + weather expected value from step 1
  boosted   gradient boosting on yesterday, last week, the profile, hour, day type and weather
Weather uses observed outdoor temperature as a stand-in for a weather forecast.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

import config as cfg
from detect import role

m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
m["role"] = [role(p, i, u) for p, i, u in zip(m.plant_code, m.point_id, m.unit)]
m = m[~m.role.isin(["context", "compressor"])].sort_values(["plant_code", "point_id", "timestamp"]).copy()
g = m.groupby(["plant_code", "point_id"])
for lag, name in [(24, "lag24"), (168, "lag168")]:
    shifted = g[["timestamp", "value_clean", "usable"]].shift(lag)
    ok = (m.timestamp - shifted.timestamp == pd.Timedelta(hours=lag)) & shifted.usable.fillna(False).astype(bool)
    m[name] = shifted.value_clean.where(ok)
m = m[m.usable & m.lag24.notna() & m.exp_med.notna()]
m["y"] = m.value_clean - m.exp_med
X_cols = ["d24", "d168", "hour", "weekend", "exp_sig", "outdoor"]
m["d24"], m["d168"] = m.lag24 - m.exp_med, m.lag168 - m.exp_med
m["weekend"] = (m.daytype == "weekend").astype(int)
tr = m[m.split == "train"]
gb = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, random_state=0)
gb.fit(tr[X_cols], tr.y)
m["fc_naive"], m["fc_profile"] = m.lag24, m.exp_med
m["fc_boosted"] = m.exp_med + gb.predict(m[X_cols])

rows = []
for (split, rl), d in m[m.split != "train"].groupby(["split", "role"]):
    mae = {k: (d.value_clean - d[f"fc_{k}"]).abs().mean() for k in ["naive", "profile", "boosted"]}
    best = min(mae, key=mae.get)
    rows.append({"split": split, "group": rl, "hours": len(d), **{f"MAE_{k}": round(v, 2) for k, v in mae.items()},
                 "best": best, "improvement_vs_naive_%": round(100 * (1 - mae[best] / mae["naive"]), 1)})
res = pd.DataFrame(rows)
for split, d in m[m.split != "train"].groupby("split"):
    mae = {k: (d.value_clean - d[f"fc_{k}"]).abs().mean() for k in ["naive", "profile", "boosted"]}
    print(f"{split:9s} ALL  MAE naive {mae['naive']:.2f} | profile {mae['profile']:.2f} | boosted {mae['boosted']:.2f} | "
          f"boosted vs naive {100 * (1 - mae['boosted'] / mae['naive']):.1f}% better")
print(res.to_string(index=False))
res.to_csv(cfg.OUT / "forecast_comparison.csv", index=False)
m[["plant_code", "point_id", "timestamp", "value_clean", "fc_naive", "fc_profile", "fc_boosted"]].to_pickle(cfg.OUT / "forecast_hourly.pkl")
