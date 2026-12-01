"""Phase 3: score frozen v3.1 alone and v3.1 plus a candidate model's alerts on the real replay, with the same scorer.

  python tools/compare_real.py --name compressor --alerts candidates/alerts_compressor.csv
Reads the v3.1 alerts in outputs/ and the candidate's alert file (alert_utils layout), runs score.score() on both and
writes outputs/phase3/real_<name>.csv (one row per metric, before and after). The answer key is read only by score.py.
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

SYS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYS))
import config as cfg  # noqa: E402
import score          # noqa: E402


def metrics(al):
    caught, quiet, fal, fa = score.score(al)
    rows = [("events caught", f"{int(caught.caught.sum())}/{len(caught)}"), ("targets met", f"{int(caught.target_met.sum())}/{len(caught)}")]
    rows += [(f"{r.event} first alert", f"{r.first_alert} ({r.days_after_start:+g} d, {r.highest_level})" if r.caught else "missed")
             for r in caught.itertuples()]
    rows += [("should-not wrong alerts", int(quiet.wrong_alerts.sum()))] + [(f"{r.event} wrong alerts", int(r.wrong_alerts)) for r in quiet.itertuples()]
    for r in fal.itertuples():
        rows += [(f"false alerts per week {r.plant} (Jul-Sep)", f"{r.per_week} ({r.false_alerts_jul_sep})"),
                 (f"false alerts real June {r.plant}", int(r.false_alerts_june_real)),
                 (f"total alerts per week {r.plant} (Jul-Sep)", r.total_alerts_per_week)]
    return pd.DataFrame(rows, columns=["metric", "value"]), fa


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--alerts", nargs="+", required=True, help="candidate alert files, relative to outputs/")
    a = ap.parse_args()
    base = score.load_alerts()
    extra = []
    for f in a.alerts:
        x = pd.read_csv(cfg.OUT / f)
        if len(x): extra.append(x.rename(columns={"rule": "rules"}).assign(start_hour=pd.to_datetime(x.start).dt.hour)[score.COLS])
    cand = pd.concat([base] + extra, ignore_index=True)
    cand["points"] = cand["points"].fillna("")
    (b, fa_b), (c, fa_c) = metrics(base), metrics(cand)
    out = b.merge(c, on="metric", suffixes=(" v3.1", f" v3.1 + {a.name}"), sort=False)
    d = cfg.OUT / "phase3"; d.mkdir(exist_ok=True)
    out.to_csv(d / f"real_{a.name}.csv", index=False)
    pd.set_option("display.width", 200); pd.set_option("display.max_rows", 200)
    print(out.to_string(index=False))
    new_fa = fa_c.merge(fa_b, how="left", indicator=True).query("_merge == 'left_only'")
    print(f"\nfalse alerts the candidate adds (all periods): {len(new_fa)}")
    if len(new_fa): print(new_fa[["plant_code", "date", "end_date", "rules", "points", "status"]].to_string(index=False))


if __name__ == "__main__":
    main()
