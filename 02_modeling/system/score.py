"""Step 6: score the alerts against the 26 known events (answer key used ONLY here)."""
import pandas as pd

import config as cfg

ALL = "*"
RANK = {"Watch": 1, "Attention": 2, "Critical": 3}
SHOULD_ALERT = {  # event: (plant, points, start, end, target)
    "E01": ("A", ALL, "2026-06-09", "2026-06-09", "same day"),
    "E02": ("B", ALL, "2026-06-09", "2026-06-09", "same day"),
    "E03": ("A", ["uf_3_qfm", "uf_4_qfm"], "2026-06-01", "2026-07-15", "by 2026-06-02"),
    "E04": ("A", ["uf_3_qfm", "uf_4_qfm"], "2026-09-07", "2026-09-30", ""),
    "E05": ("A", ["uc_1_engine_room", "discharge_pressure"], "2026-06-30", "2026-06-30", "same day"),
    "E06": ("A", ["uc_1_engine_room"], "2026-08-09", "2026-08-26", ""),
    "E09": ("A", ["uc_9_10_cooler"], "2026-07-06", "2026-09-30", ""),
    "E10": ("A", ["hpr_v1_level"], "2026-08-01", "2026-09-30", ""),
    "E11": ("A", ["uc_3_4_pre_weigh"], "2026-04-01", "2026-09-30", "standing item"),
    "E14": ("B", ALL, "2026-08-19", "2026-08-20", "same day"),
    "E16": ("B", ["motor_load_c01", "oil_pump_pres_c01", "oil_temp_c01", "oil_sep_temp_c01"], "2026-07-08", "2026-09-30", "weak"),
    "E17": ("B", ["sf_1_spiral_freezer_1"], "2026-09-14", "2026-09-30", ""),
    "E18": ("B", ["motor_load_c03"], "2026-09-18", "2026-09-30", "weak"),
    "E23": ("C", ["queso_cup_chiller"], "2026-06-25", "2026-07-22", ""),
    "E24": ("C", ["protein_room_front"], "2026-06-01", "2026-08-05", ""),
    "E25": ("C", ["freezer"], "2026-08-01", "2026-09-30", ""),
}
SHOULD_NOT = {
    "E07": ("A", ["uc_25"], "2026-08-04", "2026-08-10"),
    "E08": ("A", ALL, "2026-09-15", "2026-09-15"),
    "E12": ("B", ["uc_4_filling_room"], "2026-06-25", "2026-07-08"),
    "E13": ("B", ["uc_7_boxing_and_dock"], "2026-04-01", "2026-09-30"),
    "E15": ("B", ALL, "2026-08-31", "2026-08-31"),
    "E19": ("B", ["compressors", "motor_load_c01", "motor_load_c02"], "2026-04-01", "2026-09-30"),
    "E21": ("C", ["back_dock_temp"], "2026-05-20", "2026-06-04"),
    "E22": ("C", ["back_dock_temp"], "2026-09-03", "2026-09-12"),
}


def load_alerts():
    ev = pd.read_csv(cfg.OUT / "alerts_events.csv")
    ev["end_date"] = pd.to_datetime(ev["end"]).dt.strftime("%Y-%m-%d")
    sl = pd.read_csv(cfg.OUT / "alerts_slow.csv")
    sl = sl.rename(columns={"point_id": "points", "rule": "rules", "start": "date", "end": "end_date"})
    al = pd.concat([ev[["plant_code", "date", "end_date", "level", "rules", "points", "status"]],
                    sl[["plant_code", "date", "end_date", "level", "rules", "points", "status"]]], ignore_index=True)
    al["points"] = al["points"].fillna("")
    al["start_hour"] = pd.to_datetime(ev["start"]).dt.hour.reindex(al.index).fillna(0)
    return al


def matches(al, plant, pts, s, e):
    hit = (al.plant_code == plant) & (al.date <= e) & (al.end_date >= s)
    if pts == ALL:   # sudden whole-plant events: only same-period hourly events count, not long slow episodes
        hit &= ~al.rules.str.contains("drift|peak_")
    if pts != ALL:
        hit &= al.points.apply(lambda x: bool(set(x.split(",")) & set(pts)))
    return hit


def score(al):
    al = al.copy()
    al["matched"] = False
    rows = []
    for eid, (p, pts, s, e, target) in SHOULD_ALERT.items():
        hit = matches(al, p, pts, s, e)
        al.loc[hit, "matched"] = True
        h = al[hit].sort_values("date")
        first = h.date.iloc[0] if len(h) else None
        lead = (pd.Timestamp(first) - pd.Timestamp(s)).days if first else None
        met = {"same day": first == s, "by 2026-06-02": first is not None and first <= "2026-06-02",
               "standing item": (h.status == "standing item").any()}.get(target, first is not None)
        rows.append({"event": eid, "plant": p, "caught": first is not None, "first_alert": first, "days_after_start": lead,
                     "highest_level": max(h.level, key=RANK.get) if len(h) else None, "target": target or "caught", "target_met": bool(met)})
    caught = pd.DataFrame(rows)
    bad = []
    for eid, (p, pts, s, e) in SHOULD_NOT.items():
        hit = matches(al, p, pts, s, e) & (al.status == "new")
        if eid == "E08":   # the data gap starts at 14:00; earlier alerts that day are unrelated
            hit &= al.start_hour.ge(14)
        if eid == "E19":  # compressor trips on the real fault days are correct, not E19 violations
            hit &= ~al.date.isin(["2026-06-09", "2026-08-19", "2026-08-20"])
        bad.append({"event": eid, "plant": p, "wrong_alerts": int(hit.sum())})
    quiet = pd.DataFrame(bad)
    # False alerts: new alerts (not explained, not standing) that match no real event.
    fa = al[(al.status == "new") & ~al.matched]
    weeks = {"July-September (simulated)": (fa.date >= "2026-07-01", 92 / 7), "June (real days)": (fa.date.str.startswith("2026-06"), None)}
    fal = []
    for p in cfg.PLANTS:
        test = fa[(fa.plant_code == p) & (fa.date >= "2026-07-01")]
        fal.append({"plant": p, "false_alerts_jul_sep": len(test), "per_week": round(len(test) / (92 / 7), 1),
                    "false_alerts_june_real": int(((fa.plant_code == p) & fa.date.str.startswith("2026-06")).sum())})
    return caught, quiet, pd.DataFrame(fal), fa


if __name__ == "__main__":
    al = load_alerts()
    caught, quiet, fal, fa = score(al)
    pd.set_option("display.width", 200)
    print("SHOULD ALERT"); print(caught.to_string(index=False))
    print(f"\ncaught {caught.caught.sum()}/{len(caught)} | targets met {caught.target_met.sum()}/{len(caught)}")
    print("\nSHOULD NOT ALERT"); print(quiet.to_string(index=False))
    print("\nFALSE ALERTS"); print(fal.to_string(index=False))
    print("\nfalse alerts by rule (Jul-Sep):"); print(fa[fa.date >= "2026-07-01"].groupby(["plant_code", "rules"]).size().sort_values(ascending=False).head(15).to_string())
    caught.to_csv(cfg.OUT / "score_should_alert.csv", index=False); quiet.to_csv(cfg.OUT / "score_should_not.csv", index=False)
    fal.to_csv(cfg.OUT / "score_false_alerts.csv", index=False)
