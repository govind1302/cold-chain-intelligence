"""Score a bench run: the frozen v3 alerts against the injected fault labels.

  python tools/score_sim.py --run open1                                  (labels from outputs/sim/open1/labels.csv)
  python tools/score_sim.py --run blind1 --labels ~/cci_blind_labels/blind1_labels.csv
  python tools/score_sim.py --run open1 --out v3_1                      (alerts and scores in outputs/sim/open1/v3_1)
  python tools/score_sim.py --run open2 --out v3_1 --with candidates/alerts_compressor.csv --tag compressor
                            (v3.1 plus a Phase 3 candidate's alerts; scores in outputs/sim/open2/v3_1/compressor)
Only this script reads the labels. Matching (fixed before any blind run):
  should-alert fault  caught when a NOTIFYING alert (new or getting worse; not explained, not standing) at the same
                      plant uses one of the fault's allowed rules and names one of its sensors (a plant event that
                      names no sensor counts for faults that allow plant events), and starts in the window:
                        hours faults: open at some point from 1 hour before the start to 6 hours after the end
                                      (lead 0 when it was merged into an event that began earlier)
                        days faults:  from the start day to 3 days after the end
                      lead time = first such alert - fault start (hours, or days for slow faults)
  must-not fault      wrong alert = a notifying detection alert (any rule except operations records) on its sensors
                      (any sensor for a plant-wide data problem) that starts between 1 hour before and 3 hours after it
  false alert         a notifying detection alert in the scoring period that matches no should-alert fault and is not
                      a wrong alert; per plant per week. Operations exceptions are counted apart, as on the real data.
  smallest size reliably caught: the smallest size from which every instance of it and of every larger size is caught.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

SYS = Path(__file__).resolve().parents[1]
NOTIFY = {"new", "getting worse"}
RANK = {"Watch": 1, "Attention": 2, "Critical": 3}
SIZES = ["small", "medium", "large"]


def split(x):
    return [p for p in str(x).replace(";", ",").split(",") if p and p != "nan"]


def load_alerts(out, extra=()):
    parts = []
    ev = pd.read_csv(out / "alerts_events.csv")
    parts.append(pd.DataFrame({"plant": ev.plant_code, "start": pd.to_datetime(ev.start), "end": pd.to_datetime(ev.end), "level": ev.level,
                               "rules": ev.rules, "points": ev.points, "status": ev.status, "family": "controller"}))
    sl = pd.read_csv(out / "alerts_slow.csv")
    if len(sl):
        parts.append(pd.DataFrame({"plant": sl.plant_code, "start": pd.to_datetime(sl.start), "end": pd.to_datetime(sl.end) + pd.Timedelta(hours=23),
                                   "level": sl.level, "rules": sl.rule, "points": sl.point_id, "status": sl.status, "family": "controller"}))
    for f in ["alerts_ammonia.csv", "alerts_setpoint.csv", "alerts_ops.csv", "alerts_compressor.csv", *extra]:
        if not (out / f).exists(): continue                    # alerts_compressor.csv exists from v3.2 on
        x = pd.read_csv(out / f)
        if len(x):
            parts.append(pd.DataFrame({"plant": x.plant_code, "start": pd.to_datetime(x.start), "end": pd.to_datetime(x.end), "level": x.level,
                                       "rules": x.rule, "points": x.points, "status": x.status, "family": x.family}))
    a = pd.concat(parts, ignore_index=True)
    a["pts"] = a.points.map(split); a["rule_set"] = a.rules.map(lambda r: set(split(r)))
    return a.reset_index(drop=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--labels")
    ap.add_argument("--out", default="outputs")
    ap.add_argument("--with", dest="extra", nargs="*", default=[], help="candidate alert files, relative to the output folder")
    ap.add_argument("--tag", help="write the scores to a subfolder of the output folder")
    a = ap.parse_args()
    run = SYS / "outputs" / "sim" / a.run
    man = json.loads((run / "manifest.json").read_text())
    lab = pd.read_csv(Path(a.labels).expanduser() if a.labels else run / "labels.csv", keep_default_na=False, na_values=[""])
    lab["size"] = lab["size"].fillna("n/a")
    al = load_alerts(run / a.out, a.extra)
    dest = run if a.out == "outputs" else run / a.out
    if a.tag: dest = dest / a.tag; dest.mkdir(exist_ok=True)
    t0, t_end = pd.Timestamp(man["test_start"]), pd.Timestamp(man["test_end"]) + pd.Timedelta(days=1)
    al = al[(al.start >= t0 - pd.Timedelta(days=3)) & (al.start < t_end)].copy()
    notify = al.status.isin(NOTIFY)
    al["matched"], al["wrong"] = False, False
    rows = []
    for L in lab.itertuples():
        s, e = pd.Timestamp(L.start), pd.Timestamp(L.end)
        pts = set(split(L.points)); rules = set(split(L.match_rules))
        same = al.plant == L.plant
        if L.should_alert:
            # hours faults: the alert is open at some point from 1 h before the start to 6 h after the end (an hourly alert
            # can be merged into an event that began earlier); days faults: the alert starts from the start day on.
            if L.timescale == "hours": win = (al.start <= e + pd.Timedelta(hours=6)) & (al.end >= s - pd.Timedelta(hours=1))
            else: win = (al.start >= s.normalize()) & (al.start <= e.normalize() + pd.Timedelta(days=3))
            rule_ok = al.rule_set.map(lambda r: bool(r & rules))
            pt_ok = al.pts.map(lambda x: bool(set(x) & pts) or "compressors" in x and "compressors" in pts or (not x and "plant_event" in rules))
            hit = same & win & rule_ok & pt_ok
            al.loc[hit, "matched"] = True
            h = al[hit & notify].sort_values("start")
            first = h.start.iloc[0] if len(h) else None
            lead = None if first is None else (max(0.0, (first - s).total_seconds() / 3600) if L.timescale == "hours" else (first.normalize() - s.normalize()).days)
            rows.append({**L._asdict(), "caught": first is not None, "first_alert": first, "lead": lead, "lead_unit": "hours" if L.timescale == "hours" else "days",
                         "level": max(h.level, key=RANK.get) if len(h) else None, "rules_seen": ";".join(sorted(set().union(*h.rule_set))) if len(h) else "",
                         "shown_not_paged": bool((hit & ~notify).any()) and first is None, "wrong_alerts": 0})
        else:
            ov = (al.start <= e + pd.Timedelta(hours=3)) & (al.start >= s - pd.Timedelta(hours=1))   # alerts that START in the fault
            pt_ok = al.pts.map(lambda x: True) if "*" in pts else al.pts.map(lambda x: bool(set(x) & pts))
            w = same & ov & pt_ok & notify & al.family.ne("operations")
            al.loc[w, "wrong"] = True
            rows.append({**L._asdict(), "caught": None, "first_alert": None, "lead": None, "lead_unit": None, "level": None,
                         "rules_seen": ";".join(sorted(set().union(*al[w].rule_set))) if w.any() else "", "shown_not_paged": False,
                         "wrong_alerts": int(w.sum())})
    res = pd.DataFrame(rows).drop(columns=["Index"])
    # By type and size.
    sa = res[res.should_alert].copy()
    sa["caught"] = sa.caught.astype(bool); sa["lead"] = pd.to_numeric(sa.lead)
    by = sa.groupby(["type", "size"]).agg(instances=("caught", "size"), caught=("caught", "sum"),
                                          median_lead=("lead", "median"), unit=("lead_unit", "first"),
                                          levels=("level", lambda x: ",".join(sorted(set(x.dropna()))))).reset_index()
    by["rate"] = (by.caught.astype(float) / by.instances).round(2)
    small = []
    for t, g in sa.groupby("type"):
        order = [z for z in SIZES if z in set(g["size"])] or sorted(set(g["size"]))
        ok = {z: g[g["size"] == z].caught.all() for z in order}
        smallest = next((z for i, z in enumerate(order) if all(ok[y] for y in order[i:])), "none")
        sv = g[g["size"] == smallest].size_value.iloc[0] if smallest != "none" else ""
        small.append({"type": t, "smallest_size_reliably_caught": smallest, "size_value": sv})
    small = pd.DataFrame(small)
    mn = res[~res.should_alert].groupby(["type", "size"]).agg(instances=("wrong_alerts", "size"), wrong_alerts=("wrong_alerts", "sum"),
                                                              faults_with_wrong=("wrong_alerts", lambda x: int((x > 0).sum())),
                                                              rules=("rules_seen", lambda x: ";".join(sorted(set(";".join(x).split(";")) - {""})))).reset_index()
    weeks = man["test_days"] / 7
    test = al[(al.start >= t0) & notify]
    fa = test[~test.matched & ~test.wrong & test.family.ne("operations")]
    ops = test[test.family.eq("operations")]
    far = pd.DataFrame([{"plant": p, "false_alerts": int((fa.plant == p).sum()), "per_week": round((fa.plant == p).sum() / weeks, 1),
                         "ops_exceptions_per_week": round((ops.plant == p).sum() / weeks, 1),
                         "total_alerts_per_week": round((test.plant == p).sum() / weeks, 1)} for p in ["A", "B", "C"]])
    by_rule = fa.assign(r=fa.rules).groupby(["plant", "r"]).size().sort_values(ascending=False)
    for name, df in [("faults", res), ("by_type_size", by), ("smallest_caught", small), ("must_not", mn), ("false_alerts", far)]:
        df.to_csv(dest / f"score_{name}.csv", index=False)
    pd.set_option("display.width", 230); pd.set_option("display.max_colwidth", 60); pd.set_option("display.max_rows", 200)
    print(f"run {a.run} ({a.out}): {len(lab)} faults ({int(lab.should_alert.sum())} should alert, {int((~lab.should_alert).sum())} must not); "
          f"scoring {man['test_start']} to {man['test_end']} ({weeks:.0f} weeks)")
    print("\nSHOULD ALERT: detection rate and lead time by type and size"); print(by.to_string(index=False))
    print("\nSMALLEST SIZE RELIABLY CAUGHT"); print(small.to_string(index=False))
    print("\nMUST NOT ALERT"); print(mn.to_string(index=False))
    print("\nFALSE ALERTS (scoring period)"); print(far.to_string(index=False))
    print("\nfalse alerts by rule:"); print(by_rule.head(12).to_string())
    print(f"\ncaught {int(sa.caught.sum())}/{len(sa)} should-alert faults; must-not faults with a wrong alert: "
          f"{int((res[~res.should_alert].wrong_alerts > 0).sum())}/{int((~res.should_alert).sum())}")


if __name__ == "__main__":
    main()
