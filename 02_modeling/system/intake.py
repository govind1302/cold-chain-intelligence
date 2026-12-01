"""Phase 5: new-data intake. One night's controller exports -> checked, cleaned rows appended to a working dataset.

  python intake.py --date 2026-09-30 --live outputs/live/data        add that night's raw exports to the working data
  python intake.py --verify 2026-09-15 2026-09-30 2026-06-09          rebuild real nights from their raw files and compare
                                                                      with data/cleaned_v2 (must match exactly)
  python intake.py --check-history                                    run the general zero-fill check on every real export
Raw exports are read from RAW_ROOT (default: the client data folder, see config.REVIEWS_DIR's parent), both layouts:
"04 Extended History" nightly files (PlantA_2026-09-30_nightly-export.txt) and "01 Raw Controller Exports" per-report
June files. Parsing is 00_data_cleaning/parse.py; cleaning is the team's build.py rules (names, units, report-body date,
setpoint links, duplicates, dead / implausible / stuck sensors, unavailable setpoints) through tools/cleaning_rules.py,
plus one rule the cleaning code does not have:
  general zero-fill  an hour of one export file is zero-filled when at least 80% of the file's never-zero points (and at
                     least 3) read exactly 0.0. Never-zero: a point that is exactly 0 in under 1% of its real April-September
                     hours (unknown new points: temperatures and pressures that are not setpoints or compressor readings).
                     Those hours get quality_flag export_truncated_zero_fill, a blank value_clean and a data-health notice,
                     as build.py does for the one known file (PlantA_2026-09-15, hours 14-23).
Checks written to the intake report: parse problems (values not 24, glued or bad tokens, unparsed lines), expected reports
missing, points never seen before, usual points missing, report-body date different from the file name, sensor flags.
The working dataset is a copy (outputs/live/data); data/cleaned_v2 is never changed. A night that is taken in again
replaces its own rows. INTAKE_VERSION is written to every report.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import config as cfg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools"))
from cleaning_rules import flag_day_rows, summary_flags  # noqa: E402

INTAKE_VERSION = "1.0 (2026-11-25): build.py rules + general zero-fill check"
RAW_ROOT = Path(os.environ.get("RAW_ROOT", cfg.REVIEWS_DIR.parent)).expanduser()
RAW_DIRS = {"04 Extended History (Apr-May & Jul-Sep 2026)": "04 Extended History", "01 Raw Controller Exports": "01 Raw Controller Exports"}
UNIT = {"Deg. F.": "degF", "Deg. F": "degF", "Setpoin": "degF", "PSIG": "psig", "Psig": "psig", "% Col": "pct_level", "%FLA": "pct_FLA",
        "%": "pct_open", "PSID": "psid", "Cycles": "cycles"}
EXPECTED_REPORTS = {"Plant A": ["System Monitor Points", "Valve Group Report w/Setpoints"],
                    "Plant B": ["Area Temperatures And Vessels", "Compressor 1 Readings", "Compressor 2", "Compressor 3", "Compressor 4",
                                "Valve Group Report w/Setpoints"],
                    "Plant C": ["Temperature Report"]}
ZERO_SHARE, ZERO_MIN_POINTS, NEVER_ZERO_MAX = 0.8, 3, 0.01
LONG_COLS = ["plant", "timestamp", "date", "hour", "report", "point_id", "point", "point_label", "is_setpoint", "measures_point", "compressor",
             "unit", "value_raw", "value_clean", "quality_flag", "date_corrected", "source_folder", "source_file"]
SUM_COLS = ["plant", "date", "report", "point_id", "point", "point_label", "is_setpoint", "measures_point", "compressor", "unit", "high_raw",
            "high_time", "low_raw", "low_time", "avg_raw", "high_clean", "low_clean", "avg_clean", "n_valid_hours", "hourly_mean_clean",
            "hourly_min_clean", "hourly_max_clean", "quality_flag", "date_corrected", "source_folder", "source_file"]


def parser():
    os.environ.setdefault("WORK_DIR", str(cfg.OUT / "live" / "_work"))
    sys.path.insert(0, str(HERE.parents[1] / "00_data_cleaning"))
    import parse  # noqa: E402  (creates WORK_DIR on import)
    return parse.parse_file


def raw_files(date, root=RAW_ROOT):
    out = []
    for sub, tag in RAW_DIRS.items():
        out += [(p, tag) for p in sorted((root / sub).glob(f"Plant */Plant?_{date}_*.txt"))]
    return out


def never_zero_points(controller_dir=None, cache=None):
    """(plant, point_id) of measured points that read exactly 0.0 in under 1% of their real hours (known zero-fill excluded)."""
    cache = Path(cache or cfg.OUT / "models" / "never_zero_points.csv")
    if cache.exists(): return set(map(tuple, pd.read_csv(cache)[["plant", "point_id"]].to_numpy()))
    rows = []
    for p in cfg.PLANTS:
        h = pd.read_csv(Path(controller_dir or cfg.CONTROLLER) / f"Plant {p}" / f"Plant{p}_hourly_long.csv", low_memory=False,
                        usecols=["plant", "point_id", "is_setpoint", "value_raw", "quality_flag"])
        h = h[~h.is_setpoint & ~h.quality_flag.fillna("").str.contains("export_truncated_zero_fill")]
        share = h.assign(z=h.value_raw.eq(0.0)).groupby(["plant", "point_id"]).z.mean()
        rows += [k for k, v in share.items() if v < NEVER_ZERO_MAX]
    cache.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows, columns=["plant", "point_id"]).to_csv(cache, index=False)
    return set(rows)


def zero_fill_mask(rows, H, never_zero):
    """General zero-fill check: (n, 24) mask of hours where an export file wrote 0.0 instead of readings, and a list of
    (source_file, hours) found."""
    mask, found = np.zeros(H.shape, bool), []
    known = {(p, i) for p, i in zip(rows.plant, rows.point_id)}
    fallback = (rows.unit.isin(["degF", "psig", "psid"]) & ~rows.is_setpoint & rows.compressor.isna()).to_numpy()
    nz = np.array([(p, i) in never_zero for p, i in zip(rows.plant, rows.point_id)]) | (fallback & np.array([k not in never_zero and k not in known
                                                                                                                      for k in zip(rows.plant, rows.point_id)]))
    nz &= ~rows.is_setpoint.to_numpy()
    for f in pd.unique(rows.source_file):
        idx = np.where(rows.source_file.to_numpy() == f)[0]
        cand = idx[nz[idx]]
        if len(cand) < ZERO_MIN_POINTS: continue
        share = (H[cand] == 0.0).mean(axis=0)
        hours = [j for j in range(24) if share[j] >= ZERO_SHARE]
        if hours:
            mask[np.ix_(idx, hours)] = True
            found.append((f, hours))
    return mask, found


def blocks_to_rows(blocks, source_folder, inventory):
    """build.py's naming and linking steps for one night's parsed blocks."""
    df = pd.DataFrame(blocks)
    df["point"] = df.point.str.replace(r"\s+", " ", regex=True).str.strip()
    df["unit_orig"], df["unit"] = df.unit, df.unit.map(UNIT)
    df["date"] = df.report_date
    df["date_corrected"] = df.file_date != df.date
    df["is_setpoint"] = df.point.str.startswith("SPT ")
    df["point_label"] = df.point.replace({"V2 Liqui": "V2 Liquid Level"})
    df["point_id"] = df.point.str.lower().str.replace(r"[^a-z0-9]+", "_", regex=True).str.strip("_")
    df["compressor"] = df.point.str.extract(r"\bC0([1-4])$")[0].map(lambda x: f"C{x}" if isinstance(x, str) else None)
    inv = inventory.set_index(["plant", "point_id"])
    meas = {p: set(g[~g.is_setpoint].point) for p, g in inventory.groupby("plant")}

    def link(r):
        if not r.is_setpoint: return None
        if (r.plant, r.point_id) in inv.index:
            v = inv.loc[(r.plant, r.point_id), "measures_point"]
            return v if isinstance(v, str) else None
        s, c = r.point[4:], meas.get(r.plant, set())
        if s in c: return s
        m = [x for x in c if x.lower().startswith(s.lower())]
        return m[0] if len(m) == 1 else None
    df["measures_point"] = df.apply(link, axis=1)
    df["source_folder"] = df.source_folder.map(source_folder)
    df = df[~df.duplicated(["plant", "date", "report", "point"], keep="first")].reset_index(drop=True)
    return df


def clean(df, never_zero):
    H = np.array([[float(x) for x in v] for v in df["values"]])
    zf, found = zero_fill_mask(df, H, never_zero)
    cl, flag, masks = flag_day_rows(df, H, extra_zero_fill=zf)
    n = len(df)
    long = pd.DataFrame({c: np.repeat(df[c].to_numpy(), 24) for c in ["plant", "date", "report", "point_id", "point", "point_label", "is_setpoint",
                                                                      "measures_point", "compressor", "unit", "date_corrected", "source_folder", "source_file"]})
    long["hour"] = np.tile(np.arange(24), n)
    long["value_raw"], long["value_clean"], long["quality_flag"] = H.ravel(), cl.ravel(), flag.ravel()
    long["timestamp"] = (pd.to_datetime(long.date) + pd.to_timedelta(long.hour, unit="h")).dt.strftime("%Y-%m-%d %H:%M")
    long = long[LONG_COLS].sort_values(["date", "report", "point_id", "hour"]).reset_index(drop=True)
    S = df[["plant", "date", "report", "point_id", "point", "point_label", "is_setpoint", "measures_point", "compressor", "unit", "high", "high_time",
            "low", "low_time", "avg", "date_corrected", "source_folder", "source_file"]].copy()
    for c in ["high", "low", "avg"]:
        S[c] = S[c].astype(float); S = S.rename(columns={c: c + "_raw"})
    C = pd.DataFrame(cl)
    S["n_valid_hours"] = C.notna().sum(1).to_numpy()
    S["hourly_mean_clean"], S["hourly_min_clean"], S["hourly_max_clean"] = C.mean(1).round(2).to_numpy(), C.min(1).to_numpy(), C.max(1).to_numpy()
    dq, blank_all, trunc = summary_flags(masks)
    for c in ["high", "low", "avg"]: S[c + "_clean"] = S[c + "_raw"]
    S.loc[blank_all, ["high_clean", "low_clean", "avg_clean"]] = np.nan
    S.loc[trunc, "avg_clean"] = np.nan
    S["quality_flag"] = dq
    S = S[SUM_COLS].sort_values(["date", "report", "point_id"]).reset_index(drop=True)
    return long, S, found


def coverage(date, df, found):
    have = df.groupby(["plant", "report"]).size()
    rows = []
    for p, reps in EXPECTED_REPORTS.items():
        for r in reps:
            n = int(have.get((p, r), 0))
            rows.append({"plant": p, "date": date, "report": r, "n_points": n, "present": n > 0,
                         "month_type": "June sample (sparse by design)" if date.startswith("2026-06") else "full month", "note": ""})
    cov = pd.DataFrame(rows)
    for f, hours in found:
        p = df[df.source_file == f].plant.iloc[0]
        cov.loc[(cov.plant == p) & cov.present, "note"] = f"hours {hours[0]}-{hours[-1]} zero-filled (export truncated)"
    for p, g in df[df.date_corrected].groupby("plant"):
        cov.loc[(cov.plant == p) & cov.present & cov.note.eq(""), "note"] = f"data came from files named {g.file_date.iloc[0][5:]}"
    cov.loc[(cov.month_type != "full month") & ~cov.present & cov.note.eq(""), "note"] = "not exported (June sample)"
    cov.loc[(cov.month_type == "full month") & ~cov.present & cov.note.eq(""), "note"] = "missing from export"
    return cov


def take_in(date, files, inventory, never_zero):
    """Parse, check and clean one night. Returns (long, summary, coverage, report dict)."""
    parse_file = parser()
    blocks, issues = [], []
    for path, tag in files:
        b, iss = parse_file(str(path), tag); blocks += b; issues += iss
    rep = {"date": date, "intake_version": INTAKE_VERSION, "files": [Path(p).name for p, _ in files], "parse_problems": [list(map(str, i)) for i in issues]}
    if not blocks:
        cov = coverage(date, pd.DataFrame(columns=["plant", "report", "source_file", "date_corrected", "file_date"]), [])
        rep.update({"reports_missing": cov[~cov.present][["plant", "report"]].values.tolist(), "rows": 0})
        return pd.DataFrame(columns=LONG_COLS), pd.DataFrame(columns=SUM_COLS), cov, rep
    df = blocks_to_rows(blocks, RAW_DIRS, inventory)
    long, S, found = clean(df, never_zero)
    cov = coverage(date, df, found)
    known = set(zip(inventory.plant, inventory.point_id))
    seen = set(zip(df.plant, df.point_id))
    usual = {(p, i) for p, i, last in zip(inventory.plant, inventory.point_id, inventory.last_date) if last >= "2026-09-01"}
    rep.update({
        "rows": int(len(long)), "points": int(len(df)), "dates_in_files": sorted(df.date.unique()),
        "reports_missing": cov[~cov.present][["plant", "report"]].values.tolist(),
        "zero_filled": [{"file": f, "hours": f"{h[0]:02d}:00-{h[-1]:02d}:59", "n_hours": len(h)} for f, h in found],
        "new_points": sorted(f"{p}: {i}" for p, i in seen - known),
        "usual_points_missing": sorted(f"{p}: {i}" for p, i in usual - seen if p in set(df.plant)),
        "date_corrected": sorted(set(df[df.date_corrected].source_file)),
        "unknown_units": sorted(set(df[df.unit.isna()].unit_orig.astype(str))),
        "flags": {k: int(v) for k, v in pd.Series(";".join(long.quality_flag[long.quality_flag != ""]).split(";")).value_counts().items() if k}})
    return long, S, cov, rep


def notices(rep):
    """Data-health notices for the night (not alerts)."""
    out = []
    for z in rep.get("zero_filled", []):
        out.append({"plant_code": z["file"][5], "date": rep["date"], "detail": f"{z['file']}: {z['hours']} read 0.0 on every point (export truncated); "
                                                                                "those hours are ignored, not read as zeros"})
    for p, r in rep.get("reports_missing", []):
        out.append({"plant_code": p[-1], "date": rep["date"], "detail": f"report '{r}' missing from the export"})
    for x in rep.get("new_points", []):
        out.append({"plant_code": x[6], "date": rep["date"], "detail": f"new point {x[9:]}: no history, not judged until it has a normal"})
    if rep.get("parse_problems"):
        out.append({"plant_code": "", "date": rep["date"], "detail": f"{len(rep['parse_problems'])} parse problems (see intake report)"})
    return pd.DataFrame(out, columns=["plant_code", "date", "detail"])


def append(live, date, long, S, cov):
    """Write the night's rows into the working dataset (its rows for that date are replaced)."""
    ctrl = Path(live) / "Controller Data (cleaned)"
    for p in cfg.PLANTS:
        d = ctrl / f"Plant {p}"
        for name, new, key in [(f"Plant{p}_hourly_long.csv", long, "date"), (f"Plant{p}_daily_summary.csv", S, "date"), (f"Plant{p}_coverage.csv", cov, "date")]:
            old = pd.read_csv(d / name, low_memory=False)
            add = new[new.plant == f"Plant {p}"]
            if name.endswith("coverage.csv"): add = add.drop(columns="plant")
            pd.concat([old[old[key] != date], add[old.columns]], ignore_index=True).to_csv(d / name, index=False)


def verify(dates):
    """Rebuild real nights from their raw files and compare every row with data/cleaned_v2."""
    inv = pd.concat([pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_point_inventory.csv") for p in cfg.PLANTS])
    nz = never_zero_points()
    res = []
    for date in dates:
        files = raw_files(date)
        # June 4 at Plant B came in files named 06-05 (build.py C03); take those in too.
        if date == "2026-06-04": files += [f for f in raw_files("2026-06-05") if "PlantB" in f[0].name]
        long, S, cov, rep = take_in(date, files, inv, nz)
        long = long[long.date == date]
        for p in cfg.PLANTS:
            ref = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_hourly_long.csv", low_memory=False)
            ref = ref[ref.date == date].sort_values(["date", "report", "point_id", "hour"]).reset_index(drop=True)
            mine = long[long.plant == f"Plant {p}"].reset_index(drop=True)
            same = len(ref) == len(mine) and all(
                np.allclose(ref[c].to_numpy(float), mine[c].to_numpy(float), equal_nan=True) if c in ("value_raw", "value_clean")
                else (ref[c].fillna("").astype(str).str.lower() == mine[c].fillna("").astype(str).str.lower()).all()
                for c in ["point_id", "hour", "report", "unit", "is_setpoint", "measures_point", "compressor", "value_raw", "value_clean", "quality_flag",
                          "source_file"])
            refc = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_coverage.csv")
            refc = refc[refc.date == date].reset_index(drop=True)
            mc = cov[cov.plant == f"Plant {p}"].reset_index(drop=True)
            cov_same = (refc[["report", "present", "n_points"]].astype(str).values == mc[["report", "present", "n_points"]].astype(str).values).all() and \
                       (refc.note.fillna("").values == mc.note.values).all()
            res.append({"date": date, "plant": p, "rows": len(mine), "rows_cleaned_v2": len(ref), "hourly_rows_identical": bool(same),
                        "coverage_identical": bool(cov_same), "zero_filled": "; ".join(f"{z['file']} {z['hours']}" for z in rep["zero_filled"] if f"Plant{p}" in z["file"])})
    return pd.DataFrame(res)


def check_history():
    """Run the general zero-fill check on every real export (from value_raw) and list what it flags."""
    nz = never_zero_points()
    out = []
    for p in cfg.PLANTS:
        h = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_hourly_long.csv", low_memory=False)
        h = h.sort_values(["source_file", "date", "report", "point_id", "hour"])
        keys = ["plant", "date", "report", "point_id", "unit", "is_setpoint", "compressor", "source_file"]
        g = h.groupby(keys, dropna=False, sort=False)
        rows = g.size().reset_index()[keys]
        H = np.vstack(g.value_raw.apply(lambda s: s.to_numpy(dtype=float)).to_numpy())
        for f, sub in rows.groupby("source_file"):
            idx = sub.index.to_numpy()
            _, found = zero_fill_mask(rows.loc[idx].reset_index(drop=True), H[idx], nz)
            out += [{"plant": p, "file": ff, "hours": f"{hh[0]}-{hh[-1]}", "n_hours": len(hh)} for ff, hh in found]
        files = rows.source_file.nunique()
        out.append({"plant": p, "file": f"({files} export files checked)", "hours": "", "n_hours": 0})
    return pd.DataFrame(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date"); ap.add_argument("--live", default=str(cfg.OUT / "live" / "data"))
    ap.add_argument("--raw-root", default=str(RAW_ROOT))
    ap.add_argument("--verify", nargs="*"); ap.add_argument("--check-history", action="store_true")
    a = ap.parse_args()
    pd.set_option("display.width", 220)
    if a.check_history:
        print(check_history().to_string(index=False)); sys.exit(0)
    if a.verify:
        print(verify(a.verify).to_string(index=False)); sys.exit(0)
    live = Path(a.live)
    inv = pd.concat([pd.read_csv(live / "Controller Data (cleaned)" / f"Plant {p}" / f"Plant{p}_point_inventory.csv") for p in cfg.PLANTS])
    long, S, cov, rep = take_in(a.date, raw_files(a.date, Path(a.raw_root)), inv, never_zero_points())
    append(live, a.date, long, S, cov)
    print(json.dumps(rep, indent=1)[:3000])
