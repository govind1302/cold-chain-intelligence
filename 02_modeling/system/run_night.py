"""Phase 5: the one-night runner. Take in one night's exports, run the frozen models, write the morning package.

  python run_night.py --date 2026-09-28 --init     start a working dataset from data/cleaned_v2 with only the days before
                                                   2026-09-28, then run that night
  python run_night.py --date 2026-09-29            the next night (the working dataset grows one night at a time)
  python run_night.py --date 2026-09-30 --check    also compare the night's alerts with the batch replay (outputs/)
Working folders (never committed; regenerate with --init): outputs/live/data (cleaned format), outputs/live/outputs
(model outputs), outputs/live/app (the console for the working data: cd outputs/live/app && python -m http.server 8001),
outputs/live/nights/<date> (the morning package).
Steps for night D:
  1 stop unless the rule files match the frozen fingerprints (freeze_check.py)
  2 operations records up to the end of day D (replay mode: from data/cleaned_v2; logs, receipts, doors, detector
    readings, weather and energy are cut at the end of D; the production and sanitation schedule is kept whole because
    it is known in advance; work orders opened after D are left out; the detector calibration table is the 09-30 snapshot)
  3 intake.py: the night's raw controller exports -> checks, cleaning flags (with the general zero-fill check), appended
  4 the frozen steps (data_prep ... compressor_health), the forecast (saved models) and the console export, on the
    working data, with CCI_TEST_END = D
  5 morning package: morning.md (per plant: status, what notifies today, what is ongoing, data health, tomorrow's
    forecast watch list), alerts.csv, data_health.csv, forecast_next.csv, intake_report.json, manifest.json
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

import config as cfg
import freeze_check
import intake

HERE = Path(__file__).resolve().parent
LIVE = Path(os.environ.get("CCI_LIVE_DIR", HERE / "outputs" / "live"))
SRC = HERE.parents[1] / "data" / "cleaned_v2"
STEPS = ["data_prep.py", "expected.py", "step1_finalize.py", "detect.py", "ammonia.py", "setpoints.py", "ops_rules.py",
         "short_excursions.py", "compressor_health.py", "forecast.py", "export_days.py"]
OPS_TIME = {"ammonia_detector_events_2026-04_to_09.csv": "timestamp", "controller_alarm_history_2026-04_to_09.csv": "alarm_start",
            "dock_door_events_2026-04_to_09.csv": "opened", "field_rounds_handheld_2026-04_to_09.csv": "timestamp",
            "operator_shift_log_2026-04_to_09.csv": "timestamp", "receiving_log_2026-04_to_09.csv": "arrived_at_door",
            "utility_energy_daily_2026-04_to_09.csv": "date", "weather_service_hourly_2026-04_to_09.csv": "timestamp_local",
            "cmms_work_orders_2026-04_to_09.csv": "opened"}
NOTIFY = {"new", "getting worse"}
RANK = {"Watch": 1, "Attention": 2, "Critical": 3}


def init(date):
    """A working dataset with the real cleaned data before `date` (controller) and the operations records."""
    if (LIVE / "data").exists(): shutil.rmtree(LIVE / "data")
    for d in ["outputs", "nights", "app"]:
        if (LIVE / d).exists(): shutil.rmtree(LIVE / d)
    ctrl = LIVE / "data" / "Controller Data (cleaned)"
    for p in cfg.PLANTS:
        src, dst = SRC / "Controller Data (cleaned)" / f"Plant {p}", ctrl / f"Plant {p}"
        dst.mkdir(parents=True)
        for f in src.glob("*.csv"):
            x = pd.read_csv(f, low_memory=False)
            if "date" in x and not f.name.endswith("point_inventory.csv"): x = x[x.date < date]
            x.to_csv(dst / f.name, index=False)
    shutil.copytree(SRC / "00 Cleaning Documentation", LIVE / "data" / "00 Cleaning Documentation")
    (LIVE / "data" / "05 Operations Context (cleaned)").mkdir(parents=True)


def ops_until(date):
    """Operations records known at the end of `date` (replay mode)."""
    end = pd.Timestamp(date) + pd.Timedelta(hours=23, minutes=59)
    dst = LIVE / "data" / "05 Operations Context (cleaned)"
    for f in (SRC / "05 Operations Context (cleaned)").glob("*"):
        if f.suffix != ".csv": shutil.copy(f, dst / f.name); continue
        x = pd.read_csv(f, low_memory=False)
        col = OPS_TIME.get(f.name)
        if col: x = x[pd.to_datetime(x[col]) <= end]
        if f.name.startswith("cmms_work_orders"):          # what was not done yet at the end of D is still open
            later = pd.to_datetime(x.completed) > end
            x.loc[later, "completed"], x.loc[later, "status"] = np.nan, "Open"
        x.to_csv(dst / f.name, index=False)


def run_steps(date):
    env = dict(os.environ, CCI_CLEAN_DIR=str(LIVE / "data"), CCI_OUT_DIR=str(LIVE / "outputs"), CCI_TEST_END=date)
    (LIVE / "outputs" / "logs").mkdir(parents=True, exist_ok=True)
    times = {}
    for s in STEPS:
        t = time.time()
        r = subprocess.run([sys.executable, "-W", "ignore", s], cwd=HERE, env=env, capture_output=True, text=True)
        (LIVE / "outputs" / "logs" / f"{s}.log").write_text(r.stdout + r.stderr)
        times[s] = round(time.time() - t, 1)
        if r.returncode != 0: sys.exit(f"STOPPED: {s} failed\n{r.stderr[-2000:]}")
        if s == "ops_rules.py": merge_notices()
    return times


def merge_notices():
    """ops_rules.py writes the report-missing notices; the intake adds its own (zero-filled hours, new points, parse problems)."""
    out = LIVE / "outputs"
    n = pd.read_csv(out / "data_health_notices.csv")
    extra = out / "intake_notices.csv"
    if extra.exists():
        x = pd.read_csv(extra)
        n = pd.concat([n, x[~x.detail.isin(n.detail)]], ignore_index=True)
        n.to_csv(out / "data_health_notices.csv", index=False)


def collect_alerts(out):
    """Every alert family in one table: plant, family, rule, points, start, end, level, status, detail."""
    parts = []
    ev = pd.read_csv(out / "alerts_events.csv")
    parts.append(pd.DataFrame({"plant": ev.plant_code, "family": "controller", "rule": ev.rules, "points": ev.points.fillna(""),
                               "start": pd.to_datetime(ev.start), "end": pd.to_datetime(ev.end), "level": ev.level, "status": ev.status,
                               "detail": ev.detail.fillna("")}))
    sl = pd.read_csv(out / "alerts_slow.csv")
    if len(sl):
        parts.append(pd.DataFrame({"plant": sl.plant_code, "family": "controller", "rule": sl.rule, "points": sl.point_id,
                                   "start": pd.to_datetime(sl.start), "end": pd.to_datetime(sl.end) + pd.Timedelta(hours=23), "level": sl.level,
                                   "status": sl.status, "detail": sl.detail.fillna("")}))
    for f in ["alerts_ammonia.csv", "alerts_setpoint.csv", "alerts_ops.csv", "alerts_compressor.csv"]:
        if not (out / f).exists(): continue
        x = pd.read_csv(out / f)
        if len(x): parts.append(pd.DataFrame({"plant": x.plant_code, "family": x.family, "rule": x.rule, "points": x.points.fillna(""),
                                              "start": pd.to_datetime(x.start), "end": pd.to_datetime(x.end), "level": x.level, "status": x.status,
                                              "detail": x.title.fillna("") + ": " + x.detail.fillna("")}))
    a = pd.concat(parts, ignore_index=True)
    a["notifies"] = a.status.isin(NOTIFY)
    return a.sort_values(["plant", "start"]).reset_index(drop=True)


def morning(date, rep, times):
    out, night = LIVE / "outputs", LIVE / "nights" / date
    night.mkdir(parents=True, exist_ok=True)
    a = collect_alerts(out)
    day0, day1 = pd.Timestamp(date), pd.Timestamp(date) + pd.Timedelta(days=1)
    today = a[(a.start < day1) & (a.end >= day0)].copy()
    today["starts_today"] = today.start >= day0
    today.to_csv(night / "alerts.csv", index=False)
    notes = pd.read_csv(out / "data_health_notices.csv")
    notes = notes[notes.date == date]
    sf = pd.read_csv(out / "sensor_fault_notices.csv")
    sf = sf[(sf["min"] <= date) & (sf["max"] >= date)]
    health = pd.concat([notes.assign(kind="data health"), sf.assign(kind="sensor not trusted", detail=sf.point_id).rename(columns={"min": "date"})[["plant_code", "date", "detail", "kind"]]])
    health.to_csv(night / "data_health.csv", index=False)
    fc = pd.read_csv(out / "forecast_next.csv")
    fc.to_csv(night / "forecast_next.csv", index=False)
    (night / "intake_report.json").write_text(json.dumps(rep, indent=1))
    # Tomorrow's watch list: cold rooms whose forecast band reaches above 41F (their limit) in the next 24 hours.
    import detect
    cold = {(p, x) for p, xs in detect.COLD.items() for x in xs}
    fc["cold"] = [(p, x) in cold for p, x in zip(fc.plant_code, fc.point_id)]
    watch = fc[(fc.k == 1) & fc.cold & (fc.hi > 41)].groupby(["plant_code", "point_id"]).agg(hours=("hi", "size"), p50_max=("fc", "max"), p90_max=("hi", "max")).reset_index()
    names = pd.concat([pd.read_csv(LIVE / "data" / "Controller Data (cleaned)" / f"Plant {p}" / f"Plant{p}_point_inventory.csv") for p in cfg.PLANTS])
    names = dict(zip(zip(names.plant.str[-1], names.point_id), names.point))
    lines = [f"# Morning package for {date} (night run {pd.Timestamp.now():%Y-%m-%d %H:%M})", "",
             f"Models: frozen {freeze_check.VERSION}; intake {intake.INTAKE_VERSION}. Operations records up to the end of {date}.", ""]
    for p in cfg.PLANTS:
        t = today[today.plant == p]
        new = t[t.notifies & t.starts_today]
        status = max(new.level, key=RANK.get) if len(new) else "Healthy"
        lines += [f"## Plant {p}: {status}", ""]
        lines += ["What notifies today:"] + ([f"- {r.level}: {r.rule} on {r.points or 'the plant'} from {r.start:%H:%M}" + (f" ({r.detail[:140]})" if r.detail else "")
                                           for r in new.sort_values("level", key=lambda s: -s.map(RANK)).itertuples()] or ["- nothing"])
        ong = t[~(t.notifies & t.starts_today)]
        lines += ["", f"Ongoing or shown without paging: {len(ong)}"] + [f"- {r.level} {r.rule} on {r.points or 'the plant'} since {r.start:%Y-%m-%d} "
                                                                      f"({'notified on ' + f'{r.start:%Y-%m-%d}' if r.notifies else r.status})"
                                                                      for r in ong.head(8).itertuples()]
        h = health[health.plant_code.astype(str) == p]
        lines += ["", "Data health:"] + ([f"- {r.kind}: {r.detail}" for r in h.itertuples()] or ["- all reports received, no problems found"])
        w = watch[watch.plant_code == p]
        lines += ["", "Tomorrow (forecast band above 41F in a cold room):"] + ([f"- {names.get((p, r.point_id), r.point_id)}: {r.hours} hours, P50 up to {r.p50_max:.1f}F, P90 up to {r.p90_max:.1f}F"
                                                                            for r in w.itertuples()] or ["- none"]) + [""]
    (night / "morning.md").write_text("\n".join(lines))
    fp = hashlib.sha256("".join(freeze_check.fingerprints().sha256).encode()).hexdigest()[:16]
    (night / "manifest.json").write_text(json.dumps({"date": date, "models": f"frozen {freeze_check.VERSION}", "rule_files_fingerprint": fp,
                                                     "intake_version": intake.INTAKE_VERSION, "raw_files": rep.get("files", []), "step_seconds": times,
                                                     "notifying_alerts_today": int((today.notifies & today.starts_today).sum())}, indent=1))
    return today, night


def check(date, today):
    """Walk-forward check: the night's alerts that start on D against the batch replay's (outputs/, all data to 09-30)."""
    batch = collect_alerts(cfg.OUT)
    d0, d1 = pd.Timestamp(date), pd.Timestamp(date) + pd.Timedelta(days=1)
    k = ["plant", "family", "rule", "points", "start", "level", "status"]
    b = batch[(batch.start >= d0) & (batch.start < d1)][k]
    n = today[today.starts_today][k]
    m = b.merge(n, on=k, how="outer", indicator=True)
    return m


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--raw-root", default=str(intake.RAW_ROOT))
    a = ap.parse_args()
    t0 = time.time()
    changed = freeze_check.changed_files()
    if changed: sys.exit(f"STOPPED: rule files differ from frozen models {freeze_check.VERSION}: {', '.join(changed)}")
    if a.init: init(a.date)
    have = pd.read_csv(LIVE / "data" / "Controller Data (cleaned)" / "Plant A" / "PlantA_coverage.csv").date.max()
    if a.date < have:       # later nights are already in the working data: this night would be judged with them
        sys.exit(f"STOPPED: the working data runs to {have}; {a.date} is earlier. Use a new working folder with --init (CCI_LIVE_DIR).")
    ops_until(a.date)
    inv = pd.concat([pd.read_csv(LIVE / "data" / "Controller Data (cleaned)" / f"Plant {p}" / f"Plant{p}_point_inventory.csv") for p in cfg.PLANTS])
    long, S, cov, rep = intake.take_in(a.date, intake.raw_files(a.date, Path(a.raw_root)), inv, intake.never_zero_points())
    intake.append(LIVE / "data", a.date, long, S, cov)
    (LIVE / "outputs").mkdir(parents=True, exist_ok=True)
    nfile = LIVE / "outputs" / "intake_notices.csv"
    old = pd.read_csv(nfile) if nfile.exists() else pd.DataFrame(columns=["plant_code", "date", "detail"])
    pd.concat([old[old.date != a.date], intake.notices(rep)], ignore_index=True).to_csv(nfile, index=False)
    times = run_steps(a.date)
    (LIVE / "app").mkdir(exist_ok=True)
    for page in ["index.html", "analyst.html"]:
        shutil.copy(HERE / "app" / page, LIVE / "app" / page)
    today, night = morning(a.date, rep, times)
    print(f"night {a.date}: data before it ended {have}; intake {rep['rows']} rows from {len(rep['files'])} files; "
          f"zero-filled {rep.get('zero_filled', [])}; reports missing {rep.get('reports_missing', [])}")
    print(f"{int((today.notifies & today.starts_today).sum())} alerts notify today; package in {night} ({time.time() - t0:.0f}s)")
    if a.check:
        m = check(a.date, today)
        print("walk-forward check against the batch replay (alerts starting that day):")
        print(m._merge.map({"both": "same in both", "left_only": "batch only", "right_only": "night run only"}).value_counts().to_string())
        diff = m[m._merge != "both"]
        if len(diff): print(diff.to_string(index=False))
