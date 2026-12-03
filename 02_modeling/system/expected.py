"""Step 1b: expected value and normal band for every sensor and hour.

Client guidance (kickoff deck, Prediction Engine): "Baseline: expected value and band for each point,
by hour of day, adjusted for weather, production and equipment state." and "Start simple (rolling
median and spread per hour), then earn the complexity."

We build and compare three versions:
  fixed    median and MAD per sensor x hour x weekday/weekend, learned once from April-May
  rolling  the same, but learned each day from the previous 20 weekdays / 8 weekend days (no future data)
  +weather either version plus a Huber regression on outdoor temperature, kept only for sensors where
           weather clearly matters in the training months
"""
from collections import deque

import numpy as np
import pandas as pd
from sklearn.linear_model import HuberRegressor

import config as cfg

KEYS = ["plant_code", "point_id", "hour", "daytype"]
import re
COMPRESSOR = re.compile(r"_c0[1-4]$")


def _floor(unit: pd.Series) -> pd.Series:
    return unit.map(cfg.SPREAD_FLOOR).fillna(0.5)


def fixed_profile(m: pd.DataFrame) -> pd.DataFrame:
    tr = m[(m.split == "train") & m.usable]
    g = tr.groupby(KEYS)["value_clean"]
    prof = pd.DataFrame({"fixed_med": g.median(),
                         "fixed_mad": g.apply(lambda v: np.median(np.abs(v - np.median(v))))}).reset_index()
    out = m.merge(prof, on=KEYS, how="left")
    out["fixed_sig"] = np.maximum(1.4826 * out["fixed_mad"], _floor(out["unit"]))
    return out.drop(columns="fixed_mad")


def rolling_profile(m: pd.DataFrame) -> pd.DataFrame:
    """For each row, median and MAD of the previous N usable values of the same sensor, hour and day type."""
    m = m.sort_values(KEYS + ["timestamp"]).reset_index(drop=True)
    med = np.full(len(m), np.nan)
    mad = np.full(len(m), np.nan)
    vals = m["value_clean"].to_numpy()
    use = m["usable"].to_numpy()
    for (_, _, _, daytype), idx in m.groupby(KEYS, sort=False).indices.items():
        n = cfg.ROLL_WEEKENDS if daytype == "weekend" else cfg.ROLL_WEEKDAYS
        buf, pending = deque(maxlen=n), []
        floor = cfg.SPREAD_FLOOR.get(m.at[idx[0], "unit"], 0.5)
        # Compressor readings switch between running and idle (lead/lag swaps, E19 type), so gating
        # would reject normal idle hours. They learn from every usable hour instead.
        gate = not COMPRESSOR.search(m.at[idx[0], "point_id"])
        for i in idx:
            if len(buf) >= cfg.ROLL_MIN:
                w = np.fromiter(buf, float)
                c = np.median(w)
                med[i], mad[i] = c, np.median(np.abs(w - c))
            if not use[i]:
                continue
            # Do not learn from anomalous hours, unless the change has lasted REBASE_AFTER days in a row: then learn all
            # of those days at once (v3.3 candidate). v3.2 added only the latest day and started counting again, so the
            # median needed about 16 weeks, not 7 days, to follow a lasting change (e.g. a summer weekend engine room).
            if not gate or np.isnan(med[i]) or abs(vals[i] - med[i]) / max(1.4826 * mad[i], floor) <= cfg.Z_CUT:
                buf.append(vals[i]); pending = []
            else:
                pending.append(vals[i])
                if len(pending) >= cfg.REBASE_AFTER:
                    buf.extend(pending); pending = []
    m["roll_med"], m["roll_sig"] = med, np.maximum(1.4826 * mad, _floor(m["unit"]))
    return m


def outdoor_anomaly(m: pd.DataFrame, mode: str) -> np.ndarray:
    """How much warmer or colder outside it is than usual for that plant and hour.

    fixed:   usual = median for that hour in April-May (matches the fixed profile)
    rolling: usual = median for that hour over the previous 20 days (matches the rolling profile,
             so a hot summer is not counted twice)
    """
    o = m.drop_duplicates(["plant_code", "timestamp"])[["plant_code", "timestamp", "hour", "split", "outdoor"]]
    o = o.sort_values(["plant_code", "hour", "timestamp"])
    if mode == "fixed":
        norm = o[o.split == "train"].groupby(["plant_code", "hour"])["outdoor"].median().rename("outdoor_norm")
        o = o.merge(norm.reset_index(), on=["plant_code", "hour"], how="left")
    else:
        o["outdoor_norm"] = (o.groupby(["plant_code", "hour"])["outdoor"]
                              .transform(lambda s: s.shift(1).rolling(20, min_periods=5).median()))
    o["anom"] = o["outdoor"] - o["outdoor_norm"]
    return m[["plant_code", "timestamp"]].merge(o[["plant_code", "timestamp", "anom"]],
                                                 on=["plant_code", "timestamp"], how="left")["anom"].to_numpy()


def fit_weather(m: pd.DataFrame, base: str) -> pd.DataFrame:
    """Per sensor: does the reading move with outdoor temperature beyond its hourly normal? Keep only clear cases."""
    xa = f"anom_{base}"
    tr = m[(m.split == "train") & m.usable & m[xa].notna() & m[f"{base}_med"].notna()]
    rows = []
    for (p, pid), g in tr.groupby(["plant_code", "point_id"]):
        x, y = g[xa].to_numpy(), (g["value_clean"] - g[f"{base}_med"]).to_numpy()
        if len(g) < 200 or np.std(x) == 0 or np.std(y) == 0:
            continue
        r = np.corrcoef(x, y)[0, 1]
        hub = HuberRegressor().fit(x.reshape(-1, 1), y)
        rows.append({"plant_code": p, "point_id": pid, "corr": r, "slope": hub.coef_[0], "intercept": hub.intercept_})
    w = pd.DataFrame(rows)
    w["keep"] = w["corr"].abs() >= 0.3
    return w


def apply_weather(m: pd.DataFrame, w: pd.DataFrame, base: str) -> pd.DataFrame:
    k = w[w.keep][["plant_code", "point_id", "slope", "intercept"]]
    m = m.merge(k, on=["plant_code", "point_id"], how="left")
    adj = (m["slope"] * m[f"anom_{base}"] + m["intercept"]).fillna(0.0)
    m[f"{base}w_med"] = m[f"{base}_med"] + adj
    m[f"{base}w_sig"] = m[f"{base}_sig"]
    return m.drop(columns=["slope", "intercept"])


def evaluate(m: pd.DataFrame, versions: list[str]) -> pd.DataFrame:
    rows = []
    ev = m[m.usable & m.split.isin(["validate", "test"])]
    for v in versions:
        e = ev[ev[f"{v}_med"].notna()]
        err = (e["value_clean"] - e[f"{v}_med"]).abs()
        z = (e["value_clean"] - e[f"{v}_med"]) / e[f"{v}_sig"]
        e = e.assign(group=np.select([e.point_id.str.contains("engine_room"), e.unit.eq("degF") & e.point_id.str.match(r"^(uc_|bulk|front|queso)") & ~e.point_id.str.contains("engine|maint|boxing|ret_|cook"),
                                      e.unit.eq("degF") & e.point_id.str.match(r"^(uf_|sf_|freezer|blast)")],
                                     ["engine room", "cold rooms", "freezers"], "other"))
        for (split, grp), idx in e.groupby(["split", "group"]).groups.items():
            rows.append({"version": v, "split": split, "group": grp, "rows": len(idx),
                         "MAE": err.loc[idx].mean(), "pct_outside_band": 100 * (z.loc[idx].abs() > cfg.Z_CUT).mean()})
        for split, idx in e.groupby("split").groups.items():
            rows.append({"version": v, "split": split, "group": "ALL", "rows": len(idx),
                         "MAE_degF": err.loc[idx][e.loc[idx, "unit"] == "degF"].mean(),
                         "MAE_psig": err.loc[idx][e.loc[idx, "unit"] == "psig"].mean(),
                         "pct_outside_band": 100 * (z.loc[idx].abs() > cfg.Z_CUT).mean()})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    m = pd.read_pickle(cfg.OUT / "model_hourly.pkl")
    m = fixed_profile(m)
    m = rolling_profile(m)
    m["anom_fixed"] = outdoor_anomaly(m, "fixed")
    m["anom_roll"] = outdoor_anomaly(m, "rolling")
    wf, wr = fit_weather(m, "fixed"), fit_weather(m, "roll")
    m = apply_weather(m, wf, "fixed")
    m = apply_weather(m, wr, "roll")
    print("weather-sensitive sensors (|corr| >= 0.3):", int(wf.keep.sum()), "fixed /", int(wr.keep.sum()), "rolling")
    print(wr[wr.keep].sort_values("corr", ascending=False)[["plant_code", "point_id", "corr", "slope"]].round(2).head(12).to_string(index=False))
    res = evaluate(m, ["fixed", "fixedw", "roll", "rollw"])
    print(res.round(2).to_string(index=False))
    m.to_pickle(cfg.OUT / "expected_hourly.pkl")
    res.to_csv(cfg.OUT / "step1_expected_value_comparison.csv", index=False)
    wr.to_csv(cfg.OUT / "step1_weather_sensitivity.csv", index=False)
