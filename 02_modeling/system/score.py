"""Step 6: score the alerts against the 26 known events (answer key used ONLY here).

Alert families (see alert_utils.py): controller, setpoint and ammonia alerts are DETECTIONS and are scored as right
or wrong against the answer key. Operations alerts (out-of-spec receipts, long dock-door openings) are facts read
straight from the records; the answer key does not list them, so they are counted and reported separately instead
of being called false alerts. Both views are printed. Data-health notices are not alerts and are not scored.
"""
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
    "E10": ("A", ["hpr_v1_level", "GD-A-04"], "2026-08-01", "2026-09-30", ""),   # answer key names detector GD-A-04
    "E11": ("A", ["uc_3_4_pre_weigh"], "2026-04-01", "2026-09-30", "standing item"),
    "E14": ("B", ALL, "2026-08-19", "2026-08-20", "same day"),
    "E16": ("B", ["motor_load_c01", "oil_pump_pres_c01", "oil_temp_c01", "oil_sep_temp_c01"], "2026-07-08", "2026-09-30", "weak"),
    "E17": ("B", ["sf_1_spiral_freezer_1"], "2026-09-14", "2026-09-30", ""),
    "E18": ("B", ["motor_load_c03"], "2026-09-18", "2026-09-30", "weak"),
    "E20": ("B", [f"GD-B-0{i}" for i in range(1, 7)], "2026-08-29", "2026-09-30", "same day"),  # calibration overdue (rule A6)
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


# Strict scoring (v3.3 candidate, reported next to the standard score, never instead of it). The standard score counts
# an event as caught when ANY alert touches its sensors in its window, including alerts that never notify (standing items,
# "explained") and, for whole-plant events, any hourly alert at that plant that day. Strict scoring asks more:
#   1. only alerts that notify someone count (status "new" or "getting worse");
#   2. whole-plant events need an alert on the sensor that shows the event (below), not just any alert at the plant;
#   3. a "standing item" target needs a notifying alert at some point AND the standing item.
# False alerts are then every notifying detection alert that no event matches under these rules.
STRICT_POINTS = {
    "E01": ["hpr_v1_level"],                                  # receiver at 0% during production
    "E02": ["compressors", "motor_load_c01"],                  # C-1 out, no backup (comp_trip writes "compressors")
    "E14": ["compressors"],                                    # power blip: compressor trip
}

EXTRA = ["alerts_ammonia.csv", "alerts_setpoint.csv", "alerts_ops.csv",   # Phase 1 rule modules
         "alerts_compressor.csv"]                                          # v3.2: compressor health (Phase 3 model 1)
# Statuses that notify someone. "getting worse" re-notifies an open issue whose rate clearly rose (ammonia A4/A5).
NOTIFY = ["new", "getting worse"]
COLS = ["plant_code", "date", "end_date", "level", "rules", "points", "status", "family", "start_hour"]


def load_alerts():
    ev = pd.read_csv(cfg.OUT / "alerts_events.csv")
    ev["end_date"] = pd.to_datetime(ev["end"]).dt.strftime("%Y-%m-%d")
    ev["start_hour"] = pd.to_datetime(ev["start"]).dt.hour
    sl = pd.read_csv(cfg.OUT / "alerts_slow.csv")
    sl = sl.rename(columns={"point_id": "points", "rule": "rules", "start": "date", "end": "end_date"}).assign(start_hour=0)
    parts = [ev.assign(family="controller")[COLS], sl.assign(family="controller")[COLS]]
    for f in EXTRA:
        if (cfg.OUT / f).exists():
            x = pd.read_csv(cfg.OUT / f)
            if len(x): parts.append(x.rename(columns={"rule": "rules"}).assign(start_hour=pd.to_datetime(x.start).dt.hour)[COLS])
    al = pd.concat(parts, ignore_index=True)
    al["points"] = al["points"].fillna("")
    return al


SLOW_RULES = "drift|peak_|comp_health"   # daily rules that make multi-day episodes


def matches(al, plant, pts, s, e):
    hit = (al.plant_code == plant) & (al.date <= e) & (al.end_date >= s)
    if pts == ALL:   # sudden whole-plant events: only same-period hourly controller events count, not long slow
        # episodes and not records-based alerts (a delivery or a detector calibration is not a whole-plant event)
        hit &= ~al.rules.str.contains(SLOW_RULES) & al.family.eq("controller")
    if pts != ALL:
        hit &= al.points.apply(lambda x: bool(set(x.split(",")) & set(pts)))
    return hit


def score(al, strict=False):
    al = al.copy()
    al["matched"] = False
    rows = []
    for eid, (p, pts, s, e, target) in SHOULD_ALERT.items():
        hit = matches(al, p, pts, s, e)
        standing = (al[hit].status == "standing item").any()
        if strict:
            hit &= al.status.isin(NOTIFY)
            if pts == ALL and eid in STRICT_POINTS:
                hit &= al.points.apply(lambda x: bool(set(x.split(",")) & set(STRICT_POINTS[eid])))
        al.loc[hit, "matched"] = True
        h = al[hit].sort_values("date")
        first = h.date.iloc[0] if len(h) else None
        lead = (pd.Timestamp(first) - pd.Timestamp(s)).days if first else None
        met = {"same day": first == s, "by 2026-06-02": first is not None and first <= "2026-06-02",
               "standing item": standing and (first is not None if strict else True)}.get(target, first is not None)
        rows.append({"event": eid, "plant": p, "caught": first is not None, "first_alert": first, "days_after_start": lead,
                     "highest_level": max(h.level, key=RANK.get) if len(h) else None, "target": target or "caught", "target_met": bool(met)})
    caught = pd.DataFrame(rows)
    bad = []
    for eid, (p, pts, s, e) in SHOULD_NOT.items():
        hit = matches(al, p, pts, s, e) & al.status.isin(NOTIFY)
        if eid == "E08":   # the data gap starts at 14:00; earlier alerts that day are unrelated
            hit &= al.start_hour.ge(14)
        if eid == "E19":  # compressor trips on the real fault days are correct, not E19 violations
            hit &= ~al.date.isin(["2026-06-09", "2026-08-19", "2026-08-20"])
        bad.append({"event": eid, "plant": p, "wrong_alerts": int(hit.sum())})
    quiet = pd.DataFrame(bad)
    # False alerts: notifying detection alerts (not explained, not standing) that match no real event.
    notify = al.status.isin(NOTIFY)
    fa = al[notify & ~al.matched & al.family.ne("operations")]
    ops = al[notify & al.family.eq("operations")]          # operations exceptions: facts, never "false"
    weeks = 92 / 7
    fal = []
    for p in cfg.PLANTS:
        jul_sep = al.date >= "2026-07-01"
        test, june = fa[(fa.plant_code == p) & (fa.date >= "2026-07-01")], fa[(fa.plant_code == p) & fa.date.str.startswith("2026-06")]
        otest = ops[(ops.plant_code == p) & (ops.date >= "2026-07-01")]
        total = al[notify & jul_sep & (al.plant_code == p)]
        fal.append({"plant": p, "false_alerts_jul_sep": len(test), "per_week": round(len(test) / weeks, 1),
                    "false_alerts_june_real": len(june),
                    "ops_exceptions_jul_sep": len(otest), "ops_exceptions_per_week": round(len(otest) / weeks, 1),
                    "total_alerts_jul_sep": len(total), "total_alerts_per_week": round(len(total) / weeks, 1)})
    return caught, quiet, pd.DataFrame(fal), fa


if __name__ == "__main__":
    al = load_alerts()
    caught, quiet, fal, fa = score(al)
    pd.set_option("display.width", 200)
    print("SHOULD ALERT"); print(caught.to_string(index=False))
    print(f"\ncaught {caught.caught.sum()}/{len(caught)} | targets met {caught.target_met.sum()}/{len(caught)}")
    print("\nSHOULD NOT ALERT"); print(quiet.to_string(index=False))
    print("\nFALSE ALERTS (detections only) | OPERATIONS EXCEPTIONS (grouped receipt/dock alerts, never false) | TOTAL ALERTS (everything that notifies)")
    print(fal.to_string(index=False))
    print("\nfalse alerts by rule (Jul-Sep):"); print(fa[fa.date >= "2026-07-01"].groupby(["plant_code", "rules"]).size().sort_values(ascending=False).head(15).to_string())
    caught.to_csv(cfg.OUT / "score_should_alert.csv", index=False); quiet.to_csv(cfg.OUT / "score_should_not.csv", index=False)
    fal.to_csv(cfg.OUT / "score_false_alerts.csv", index=False)
    # Strict scoring (see STRICT_POINTS): reported next to the standard score.
    s_caught, _, s_fal, s_fa = score(al, strict=True)
    print("\nSTRICT SCORING (only notifying alerts count; whole-plant events need the sensor that shows the event)")
    print(s_caught.to_string(index=False))
    print(f"\nstrict: caught {s_caught.caught.sum()}/{len(s_caught)} | targets met {s_caught.target_met.sum()}/{len(s_caught)}")
    print(s_fal[["plant", "false_alerts_jul_sep", "per_week", "false_alerts_june_real"]].to_string(index=False))
    s_caught.to_csv(cfg.OUT / "score_strict_should_alert.csv", index=False)
    s_fal.to_csv(cfg.OUT / "score_strict_false_alerts.csv", index=False)
    fa.to_csv(cfg.OUT / "score_false_alert_list.csv", index=False)
    s_fa.to_csv(cfg.OUT / "score_strict_false_alert_list.csv", index=False)
    # How many alerts each rule raises (all alerts, by plant and period; "new" = would page someone).
    rc = al.assign(rule=al.rules.str.split(","), period=al.date.map(lambda d: "Apr-May" if d < "2026-06-01" else "June (real)" if d < "2026-07-01" else "Jul-Sep"))
    rc = rc.explode("rule")
    counts = rc.groupby(["family", "rule"]).agg(total=("plant_code", "size"), new=("status", lambda s: int((s == "new").sum())),
                                                A=("plant_code", lambda s: int((s == "A").sum())), B=("plant_code", lambda s: int((s == "B").sum())),
                                                C=("plant_code", lambda s: int((s == "C").sum()))).reset_index()
    counts.to_csv(cfg.OUT / "score_rule_counts.csv", index=False)
    print("\nALERTS PER RULE (all periods)"); print(counts.to_string(index=False))
