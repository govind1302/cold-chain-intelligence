"""Collect the whole scorecard (score.py + forecast.py results) into one tidy CSV.

Usage:  python scorecard.py                -> outputs/scorecard_current.csv
        python scorecard.py v2_baseline    -> outputs/scorecard_v2_baseline.csv
        python scorecard.py --compare v2_baseline current   (prints both side by side)
(run_all.py writes scorecard_current.csv at the end)
One row per metric, so two versions can be compared line by line.
"""
import sys

import pandas as pd

import config as cfg


def build():
    rows = []
    add = lambda metric, value, note="": rows.append({"metric": metric, "value": value, "note": note})
    sa = pd.read_csv(cfg.OUT / "score_should_alert.csv")
    sn = pd.read_csv(cfg.OUT / "score_should_not.csv")
    fa = pd.read_csv(cfg.OUT / "score_false_alerts.csv")
    add("events_caught", f"{int(sa.caught.sum())}/{len(sa)}")
    add("targets_met", f"{int(sa.target_met.sum())}/{len(sa)}")
    for r in sa.itertuples():
        add(f"{r.event}_first_alert", r.first_alert if r.caught else "missed",
            f"days after start {r.days_after_start:g}; level {r.highest_level}" if r.caught else r.target)
    add("should_not_wrong_alerts_total", int(sn.wrong_alerts.sum()), f"{len(sn)} cases")
    for r in sn.itertuples():
        add(f"{r.event}_wrong_alerts", int(r.wrong_alerts))
    for r in fa.itertuples():
        add(f"false_alerts_per_week_{r.plant}", r.per_week, f"{r.false_alerts_jul_sep} alerts Jul-Sep")
        add(f"false_alerts_june_real_{r.plant}", int(r.false_alerts_june_real))
    add("false_alerts_june_real_total", int(fa.false_alerts_june_real.sum()))
    ss, sf = cfg.OUT / "score_strict_should_alert.csv", cfg.OUT / "score_strict_false_alerts.csv"
    if ss.exists() and sf.exists():   # v3.3 candidate: strict scoring next to the standard score (score.py STRICT_POINTS)
        ss, sf = pd.read_csv(ss), pd.read_csv(sf)
        add("strict_events_caught", f"{int(ss.caught.sum())}/{len(ss)}", "only notifying alerts; whole-plant events need the event's sensor")
        add("strict_targets_met", f"{int(ss.target_met.sum())}/{len(ss)}")
        for r in ss.itertuples():
            add(f"strict_{r.event}_first_alert", r.first_alert if r.caught else "missed",
                f"days after start {r.days_after_start:g}; level {r.highest_level}" if r.caught else r.target)
        for r in sf.itertuples():
            add(f"strict_false_alerts_per_week_{r.plant}", r.per_week, f"{r.false_alerts_jul_sep} alerts Jul-Sep")
            add(f"strict_false_alerts_june_real_{r.plant}", int(r.false_alerts_june_real))
        add("strict_false_alerts_june_real_total", int(sf.false_alerts_june_real.sum()))
    if "ops_exceptions_per_week" in fa:   # operations exceptions and all alerts, reported apart from false alerts
        for r in fa.itertuples():
            add(f"ops_exceptions_per_week_{r.plant}", r.ops_exceptions_per_week, f"{r.ops_exceptions_jul_sep} grouped receipt/dock alerts Jul-Sep")
            add(f"total_alerts_per_week_{r.plant}", r.total_alerts_per_week, f"{r.total_alerts_jul_sep} notifying alerts Jul-Sep, all families")
    # Forecast (forecast.py): per horizon, P50 error against the rolling normal and copy the last day, and P10-P90 coverage.
    fc = pd.read_csv(cfg.OUT / "forecast_comparison.csv")
    for _, r in fc[fc.group == "ALL"].iterrows():
        tag = f"forecast_{r.horizon_h}h_{r.split}_{'all' if r.hours_set == 'all forecast hours' else 'baselines'}"
        add(f"{tag}_vs_rolling_normal_pct", r["forecast_vs_rolling_normal_%"], f"MAE rolling normal {r.MAE_rolling_normal:.2f}, forecast {r.MAE_forecast:.2f}; {r.hours} hours")
        add(f"{tag}_coverage_pct", r["coverage_forecast_band_%"], f"before calibration {r['coverage_quantile_band_%']:.1f}% (target 80%)")
        if r.hours_set == "with baselines":
            add(f"{tag}_vs_copy_last_day_pct", r["forecast_vs_copy_last_day_%"], f"MAE copy the last day {r.MAE_copy_last_day:.2f}")
    # How many alerts each rule raises (written by score.py).
    rc_file = cfg.OUT / "score_rule_counts.csv"
    if rc_file.exists():
        for r in pd.read_csv(rc_file).itertuples():
            add(f"alerts_{r.rule}", int(r.total), f"{r.family}; {r.new} new; A {r.A}, B {r.B}, C {r.C}")
    rv = cfg.OUT / "reviews" / "review_check.csv"
    if rv.exists():   # Phase 4: the 6 client reviews (real June)
        r = pd.read_csv(rv)
        rev, ours = r[r.side == "reviewer"], r[r.side == "ours"]
        add("review_items_agreed", f"{int(rev.outcome.str.startswith('agreed').sum())}/{len(rev)}",
            f"{int((rev.outcome == 'agreed (we alerted)').sum())} with an alert, {int((rev.outcome == 'agreed (standing item or notice)').sum())} as standing item or notice, "
            f"{int((rev.outcome == 'agreed (information in review)').sum())} as information in the review")
        add("review_items_missed_by_us", int((rev.outcome == "missed by us").sum()))
        add("our_review_day_alerts_agreed", f"{int(ours.outcome.str.startswith('agreed').sum())}/{len(ours)}", "notifying alerts on the 6 review days")
        add("our_review_day_alerts_extra", int(ours.outcome.str.startswith("extra").sum()))
        st = pd.read_csv(cfg.OUT / "reviews" / "review_status.csv")
        add("review_plant_status_same", f"{int((st.reviewer_status.str.lower() == st.our_status.str.lower()).sum())}/{len(st)}")
    notices = cfg.OUT / "data_health_notices.csv"
    if notices.exists():
        add("data_health_notices_report_missing", len(pd.read_csv(notices)), "not alerts")
    return pd.DataFrame(rows)


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--compare":
        a = pd.read_csv(cfg.OUT / f"scorecard_{sys.argv[2]}.csv")
        b = pd.read_csv(cfg.OUT / f"scorecard_{sys.argv[3]}.csv")
        c = a[["metric", "value"]].merge(b[["metric", "value", "note"]], on="metric", how="outer", suffixes=(f"_{sys.argv[2]}", f"_{sys.argv[3]}"), sort=False)
        pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 70); pd.set_option("display.max_rows", 500)
        print(c.fillna("").to_string(index=False))
    else:
        name = sys.argv[1] if len(sys.argv) > 1 else "current"
        sc = build()
        sc.to_csv(cfg.OUT / f"scorecard_{name}.csv", index=False)
        pd.set_option("display.width", 200); pd.set_option("display.max_rows", 500)
        print(sc.to_string(index=False))
        print("saved", cfg.OUT / f"scorecard_{name}.csv")
