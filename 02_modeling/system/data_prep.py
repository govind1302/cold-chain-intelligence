"""Step 1a: build one model-ready hourly table for all three plants."""
import pandas as pd

import config as cfg


def load_hourly() -> pd.DataFrame:
    frames = []
    for p in cfg.PLANTS:
        df = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_hourly_long.csv", low_memory=False)
        df["plant_code"] = p
        frames.append(df)
    h = pd.concat(frames, ignore_index=True)
    h["quality_flag"] = h["quality_flag"].fillna("")
    h["timestamp"] = pd.to_datetime(h["timestamp"])
    return h


def outdoor_temperature(h: pd.DataFrame) -> pd.DataFrame:
    """Hourly outdoor temperature per plant: weather service first, controller ambient sensor second."""
    w = pd.read_csv(cfg.OPS / "weather_service_hourly_2026-04_to_09.csv")
    w["timestamp"] = pd.to_datetime(w["timestamp_local"])
    w["plant_code"] = w["plant"].str[-1]
    w = w[["plant_code", "timestamp", "temp_F"]].rename(columns={"temp_F": "outdoor_wx"})
    amb = []
    for p, pid in cfg.CONTROLLER_AMBIENT.items():
        a = h[(h.plant_code == p) & (h.point_id == pid) & (h.quality_flag == "")]
        a = a.drop_duplicates(["timestamp"])[["plant_code", "timestamp", "value_clean"]]
        amb.append(a.rename(columns={"value_clean": "outdoor_ctrl"}))
    amb = pd.concat(amb)
    o = pd.merge(w, amb, on=["plant_code", "timestamp"], how="outer")
    o["outdoor"] = o["outdoor_wx"].fillna(o["outdoor_ctrl"])
    o["outdoor_source"] = o["outdoor_wx"].notna().map({True: "weather service", False: "controller sensor"})
    o.loc[o["outdoor"].isna(), "outdoor_source"] = "none"
    return o[["plant_code", "timestamp", "outdoor", "outdoor_source"]]


def split_of(date: pd.Series) -> pd.Series:
    d = date.astype(str)
    out = pd.Series("test", index=date.index)
    out[(d >= cfg.TRAIN[0]) & (d <= cfg.TRAIN[1])] = "train"
    out[(d >= cfg.VALIDATE[0]) & (d <= cfg.VALIDATE[1])] = "validate"
    return out


def build() -> pd.DataFrame:
    h = load_hourly()
    raw_rows = len(h)
    h = h.drop_duplicates(["plant_code", "point_id", "timestamp"])          # same reading listed in two reports
    unique_rows = len(h)
    m = h[(~h["is_setpoint"]) & h["unit"].isin(cfg.MODELED_UNITS)].copy()
    bad = m["quality_flag"].str.contains("|".join(cfg.SENSOR_FAULT_FLAGS))
    bad_days = m.loc[bad, ["plant_code", "point_id", "date"]].drop_duplicates().assign(sensor_fault_day=True)
    m = m.merge(bad_days, on=["plant_code", "point_id", "date"], how="left")
    m["sensor_fault_day"] = m["sensor_fault_day"].fillna(False).astype(bool)
    m["usable"] = (m["quality_flag"] == "") & m["value_clean"].notna() & ~m["sensor_fault_day"]
    m["daytype"] = (m["timestamp"].dt.dayofweek >= 5).map({True: "weekend", False: "weekday"})
    m["period"] = m["date"].str.startswith("2026-06").map({True: "real", False: "simulated"})
    m["split"] = split_of(m["date"])
    m = m.merge(outdoor_temperature(h), on=["plant_code", "timestamp"], how="left")
    keep = ["plant", "plant_code", "point_id", "point", "unit", "timestamp", "date", "hour", "daytype",
            "period", "split", "value_clean", "quality_flag", "sensor_fault_day", "usable", "outdoor", "outdoor_source"]
    m = m[keep].sort_values(["plant_code", "point_id", "timestamp"]).reset_index(drop=True)
    m.attrs["checks"] = {"raw_rows": raw_rows, "unique_rows": unique_rows}
    return m


if __name__ == "__main__":
    m = build()
    c = m.attrs["checks"]
    print(f"raw rows {c['raw_rows']:,} -> unique sensor-hours {c['unique_rows']:,} -> modeled rows {len(m):,}")
    print("modeled points per plant:", m.groupby("plant_code").point_id.nunique().to_dict())
    print("usable share:", round(100 * m.usable.mean(), 2), "%")
    print("rows by split:", m.groupby("split").size().to_dict())
    print("outdoor source by split:\n", m.drop_duplicates(["plant_code", "timestamp"]).groupby(["split", "plant_code"]).outdoor_source.value_counts().unstack(fill_value=0))
    m.to_pickle(cfg.OUT / "model_hourly.pkl")
    print("saved", cfg.OUT / "model_hourly.pkl")
