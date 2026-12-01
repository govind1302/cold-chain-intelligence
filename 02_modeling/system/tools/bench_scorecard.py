"""Combine the bench scores of one version over the runs into outputs/bench_<name>_scorecard.csv, and compare two.

  python tools/bench_scorecard.py --out v3_1 --name v3_1                    (reads outputs/sim/<run>/v3_1/score_*.csv)
  python tools/bench_scorecard.py --compare v3_1 v3_1_compressor           (two saved bench scorecards side by side)
--out outputs reads the score files kept at the run folder itself (the Phase 2 layout).
"""
import argparse
from pathlib import Path

import pandas as pd

SYS = Path(__file__).resolve().parents[1]
RUNS = ["blind1", "open1"]
KINDS = [("by_type_size", "should alert"), ("must_not", "must not alert"), ("false_alerts", "false alerts per week"),
         ("smallest_caught", "smallest size reliably caught")]


def build(out, runs):
    parts = []
    for r in runs:
        d = SYS / "outputs" / "sim" / r
        d = d if out == "outputs" else d / out
        for f, kind in KINDS:
            parts.append(pd.read_csv(d / f"score_{f}.csv", keep_default_na=False, na_values=[""]).assign(run=r, kind=kind))
    sc = pd.concat(parts, ignore_index=True)
    return sc[["run", "kind"] + [c for c in sc.columns if c not in ("run", "kind")]]


def headline(sc):
    rows = []
    for r, g in sc.groupby("run", sort=False):
        sa, mn, fa = g[g.kind == "should alert"], g[g.kind == "must not alert"], g[g.kind == "false alerts per week"]
        rows.append({"run": r, "caught": f"{int(sa.caught.sum())}/{int(sa.instances.sum())}",
                     "must-not with a wrong alert": f"{int(mn.faults_with_wrong.sum())}/{int(mn.instances.sum())}",
                     "false alerts per week A/B/C": " / ".join(f"{v:g}" for v in fa.sort_values("plant").per_week)})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--name")
    ap.add_argument("--runs", nargs="*", default=RUNS)
    ap.add_argument("--compare", nargs=2)
    a = ap.parse_args()
    pd.set_option("display.width", 220)
    if a.compare:
        x, y = (pd.read_csv(SYS / "outputs" / f"bench_{n}_scorecard.csv", keep_default_na=False, na_values=[""]) for n in a.compare)
        print(headline(x).merge(headline(y), on="run", suffixes=(f" {a.compare[0]}", f" {a.compare[1]}")).T.to_string(header=False))
        k = ["run", "type", "size"]
        sx, sy = (s[s.kind == "should alert"][k + ["caught", "instances", "median_lead"]] for s in (x, y))
        m = sx.merge(sy, on=k, suffixes=(f"_{a.compare[0]}", f"_{a.compare[1]}"))
        diff = m[(m.iloc[:, 3] != m.iloc[:, 6]) | (m.iloc[:, 5].astype(str) != m.iloc[:, 8].astype(str))]
        print("\nshould-alert rows that differ:"); print(diff.to_string(index=False) if len(diff) else "none")
        return
    sc = build(a.out, a.runs)
    sc.to_csv(SYS / "outputs" / f"bench_{a.name}_scorecard.csv", index=False)
    print(headline(sc).to_string(index=False))


if __name__ == "__main__":
    main()
