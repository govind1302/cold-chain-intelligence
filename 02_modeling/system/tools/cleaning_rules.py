"""The team's cleaning flags (00_data_cleaning/build.py, lines 56-134), as a function the test bench can apply to
simulated raw values. The rules are copied as they are, including their limits:
  sensor_disconnected        hourly value 459.6 (a dead sensor; its summary reads -459.67)
  export_truncated_zero_fill only for the one known file PlantA_2026-09-15_nightly-export.txt, hours 14-23
                             (build.py has no general zero-fill rule: a new zero-filled export is NOT flagged)
  implausible_value          room-temperature points above 130F; negative vessel levels
  stuck_value                a temperature point (not a setpoint, not a compressor) with one value all 24 hours
  setpoint_unavailable       Plant B setpoint rows that are all 0.0 in a file
check_against_real() proves the copy gives the same flags as the cleaned data.
"""
import re

import numpy as np
import pandas as pd

ZERO_FILL_FILE = "PlantA_2026-09-15_nightly-export.txt"
ROOM_EXCLUDE = re.compile(r"Ambient|Engine Room|HVAC")


def flag_day_rows(rows, H, extra_zero_fill=None):
    """rows: one row per point-day (plant, report, point, unit, is_setpoint, compressor, source_file);
    H: array (n, 24) of raw hourly values. Returns (clean (n, 24), flag (n, 24) strings, row-level masks).
    extra_zero_fill: optional (n, 24) mask from the intake's general zero-fill check (intake.py); it is added to the
    one known file, so the copy of build.py stays exact when it is not given."""
    n = len(rows)
    flag = np.full(H.shape, "", dtype=object)
    clean = H.astype(float).copy()

    def add(mask, name):
        for i, j in zip(*np.where(mask)):
            flag[i, j] = (flag[i, j] + ";" + name).strip(";")

    sent = np.isclose(H, 459.6)
    add(sent, "sensor_disconnected"); clean[sent] = np.nan
    trunc = np.zeros(H.shape, bool)
    zf = (rows.source_file.values == ZERO_FILL_FILE)
    trunc[np.ix_(np.where(zf)[0], range(14, 24))] = True
    if extra_zero_fill is not None: trunc |= extra_zero_fill
    trunc &= ~sent
    add(trunc, "export_truncated_zero_fill"); clean[trunc] = np.nan
    roomtemp = ((rows.unit == "degF") & ~rows.is_setpoint & rows.compressor.isna() & ~rows.point.str.contains(ROOM_EXCLUDE)).values
    imp = np.zeros(H.shape, bool); imp[roomtemp] = H[roomtemp] > 130
    imp &= ~sent
    add(imp, "implausible_value"); clean[imp] = np.nan
    neg = (rows.unit == "pct_level").values[:, None] & (H < 0)
    add(neg, "implausible_value"); clean[neg] = np.nan
    flat = ((H.max(1) == H.min(1)) & (rows.unit == "degF").values & ~rows.is_setpoint.values & rows.compressor.isna().values
            & ~sent.any(1) & ~trunc.any(1))
    stuck = np.zeros(H.shape, bool); stuck[flat, :] = True
    add(stuck, "stuck_value"); clean[stuck] = np.nan
    spt0 = np.zeros(H.shape, bool)
    bsp = (rows.plant == "Plant B").values & rows.is_setpoint.values
    for f in pd.unique(rows.source_file[bsp]):
        idx = np.where(bsp & (rows.source_file.values == f))[0]
        if (H[idx] == 0).all(): spt0[idx] = True
    add(spt0, "setpoint_unavailable"); clean[spt0] = np.nan
    masks = {"dead": sent.any(1), "trunc": trunc.any(1), "imp": imp.any(1) | neg.any(1), "stuck": stuck.any(1), "s0": spt0.any(1)}
    return clean, flag, masks


def summary_flags(masks):
    """Daily-summary quality flag and which summary values are blanked (build.py lines 125-134)."""
    n = len(masks["dead"])
    dq = np.array([""] * n, dtype=object)
    for m, name in [(masks["dead"], "sensor_disconnected"), (masks["stuck"], "stuck_value"), (masks["trunc"], "export_truncated_zero_fill"),
                    (masks["imp"], "implausible_value"), (masks["s0"], "setpoint_unavailable")]:
        dq = np.where(m, np.where(dq == "", name, dq + ";" + name), dq)
    blank_all = masks["dead"] | masks["s0"] | masks["stuck"] | masks["imp"]
    return dq, blank_all, masks["trunc"]


def check_against_real(controller_dir, plants=("A", "B", "C")):
    """Re-flag the real cleaned data from value_raw and compare with its stored quality_flag."""
    out = []
    for p in plants:
        h = pd.read_csv(controller_dir / f"Plant {p}" / f"Plant{p}_hourly_long.csv", low_memory=False)
        h["quality_flag"] = h.quality_flag.fillna("")
        h = h.sort_values(["date", "report", "point_id", "hour"])
        keys = ["plant", "date", "report", "point_id", "point", "unit", "is_setpoint", "compressor", "source_file"]
        g = h.groupby(keys, dropna=False, sort=False)
        rows = g.size().reset_index()[keys]
        H = np.vstack(g.value_raw.apply(lambda s: s.to_numpy(dtype=float)).to_numpy())
        _, flag, _ = flag_day_rows(rows, H)
        mine = pd.Series(flag.ravel()).value_counts()
        theirs = pd.Series(np.vstack(g.quality_flag.apply(lambda s: s.to_numpy()).to_numpy()).ravel()).value_counts()
        same = int((flag.ravel() == np.vstack(g.quality_flag.apply(lambda s: s.to_numpy()).to_numpy()).ravel()).sum())
        out.append({"plant": p, "hours": H.size, "same_flag": same, "flags_copy": mine.drop("", errors="ignore").to_dict(),
                    "flags_cleaned": theirs.drop("", errors="ignore").to_dict()})
    return pd.DataFrame(out)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
    import config as cfg
    r = check_against_real(cfg.CONTROLLER)
    pd.set_option("display.width", 250); pd.set_option("display.max_colwidth", 200)
    print(r.to_string(index=False))
    print("check: copy of the cleaning flags matches the cleaned data on every hour:", bool((r.same_flag == r.hours).all()))
