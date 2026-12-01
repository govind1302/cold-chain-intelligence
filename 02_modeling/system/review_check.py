"""Phase 4a: real-June check against the client's 6 sample Daily Ammonia System Reviews.

reviews/reviewer_items.csv lists what each reviewer wrote, by plant and sensor (encoded by hand from the six review
documents; used ONLY for this comparison, never by a model). Sections: status, data, attention (the review's
"Critical / investigate now"), watch, healthy, sensor (sensor and data issues), change (operational change).

For each review day we compare:
  reviewer item (attention / watch / sensor / change)  vs  anything we show that day on the same sensors
      (an alert of any status, a slow-fault episode, a sensor-fault notice, a setpoint change)  -> agreed / missed by us
  our notifying alert that day                          vs  the reviewer's items on the same sensors
      -> agreed / extra (reviewer called it healthy) / extra (reviewer did not mention it)
Writes outputs/reviews/review_check.csv, review_check_summary.csv and review_status.csv.
"""
import json
import re
import zipfile

import pandas as pd

import config as cfg
import detect

REVIEW_DAYS = ["2026-06-01", "2026-06-02", "2026-06-04", "2026-06-09", "2026-06-25", "2026-06-30"]
ITEMS = cfg.OUT.parent / "reviews" / "reviewer_items.csv"
OUTDIR = cfg.OUT / "reviews"
FLAGGED = ["attention", "watch", "standing", "sensor", "change"]
NOTIFY = ["new", "getting worse"]
COMPRESSORS = [f"motor_load_c0{i}" for i in range(1, 5)]


def split(x):
    return [p for p in str(x).replace(";", ",").split(",") if p and p != "nan"]


def our_items(day, m_day, flags, extra, slow, ev, changes, short=None):
    """Everything we show for that day, one row per alert, with the sensors it is about."""
    rows = []
    for a in ev[ev.date == day].itertuples():
        pts = split(a.points)
        if "plant_event" in a.rules:   # a plant event lists the sensors flagged in its hours
            f = flags[(flags.plant_code == a.plant_code) & flags.timestamp.between(pd.Timestamp(a.start), pd.Timestamp(a.end))]
            pts = sorted(set(pts) | set(f.point_id))
        if "comp_trip" in a.rules: pts = sorted(set(pts) | set(COMPRESSORS))
        rows.append({"plant": a.plant_code, "kind": "alert", "rule": a.rules, "level": a.level, "status": a.status,
                     "time": pd.Timestamp(a.start).strftime("%H:%M"), "points": pts})
    for s in slow[(slow.start <= day) & (slow.end >= day)].itertuples():
        rows.append({"plant": s.plant_code, "kind": "slow fault", "rule": s.rule, "level": s.level,
                     "status": "new" if s.start == day else "standing item", "time": "", "points": [s.point_id]})
    for a in extra[(extra.date <= day) & (extra.end_date >= day)].itertuples():
        rows.append({"plant": a.plant_code, "kind": a.family, "rule": a.rule, "level": a.level,
                     "status": a.status if a.date == day else "standing item", "time": pd.Timestamp(a.start).strftime("%H:%M") if a.date == day else "",
                     "points": split(a.points)})
    bad = m_day[m_day.sensor_fault_day].drop_duplicates(["plant_code", "point_id"])
    for b in bad.itertuples():
        rows.append({"plant": b.plant_code, "kind": "sensor fault notice", "rule": "sensor_fault", "level": "Notice",
                     "status": "notice", "time": "", "points": [b.point_id]})
    for c in changes[changes.first_hour_after.str.startswith(day) | changes.last_hour_before.str.startswith(day)].itertuples():
        rows.append({"plant": c.plant[-1], "kind": "setpoint change", "rule": "setpoint_change", "level": "Notice",
                     "status": "notice", "time": c.first_hour_after[11:16], "points": [c.room]})
    # Information in the rebuilt review (not alerts): short 15-minute readings that meet no rule, and equipment status.
    if short is not None and len(short):
        for r in short[(short.date == day) & (short.status == "information")].itertuples():
            rows.append({"plant": r.plant_code, "kind": "information", "rule": r.kind.replace(" ", "_"), "level": "Info",
                         "status": "information", "time": r.time, "points": [r.point_id]})
    comp = m_day[(m_day.plant_code == "B") & m_day.point_id.str.contains(r"_c0[1-4]$") & m_day.value_clean.notna()]
    if len(comp):   # Plant B compressor reports present: the review lists every compressor's state and load
        rows.append({"plant": "B", "kind": "information", "rule": "equipment_status", "level": "Info", "status": "information",
                     "time": "", "points": sorted(set(comp.point_id) | set(COMPRESSORS))})
    if (m_day.plant_code == "A").any():
        rows.append({"plant": "A", "kind": "information", "rule": "equipment_status", "level": "Info", "status": "information",
                     "time": "", "points": ["discharge_pressure", "hpr_v1_level"]})
    return rows


def check_documents(items):
    """The review documents are the source of reviewer_items.csv. Confirm all six are in cfg.REVIEWS_DIR and that the
    plant status lines encoded by hand match the 'Plant Status Summary' table in each document."""
    if not cfg.REVIEWS_DIR.exists():
        print(f"note: review folder not found ({cfg.REVIEWS_DIR}); set CCI_REVIEWS_DIR to check reviewer_items.csv against the documents")
        return
    ok = 0
    for day in REVIEW_DAYS:
        f = sorted(cfg.REVIEWS_DIR.glob(f"*{day}*.docx"))
        if not f:
            print(f"check: review document for {day} not found in {cfg.REVIEWS_DIR}"); continue
        x = zipfile.ZipFile(f[0]).read("word/document.xml").decode("utf8")
        paras = [p for p in ("".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", q)) for q in re.findall(r"<w:p[ >].*?</w:p>", x, flags=re.S)) if p.strip()]
        i = paras.index("Plant Status Summary") if "Plant Status Summary" in paras else 0
        doc = {}
        for a, b in zip(paras[i:i + 16], paras[i + 1:i + 17]):
            if re.fullmatch(r"Plant [ABC]", a): doc[a[-1]] = b.strip().lower()
        enc = items[(items.review_date == day) & (items.section == "status")].set_index("plant").item.str.lower().to_dict()
        same = all(doc.get(p) == enc.get(p) for p in cfg.PLANTS)
        ok += same
        if not same: print(f"check {day}: document status {doc} vs reviewer_items {enc}")
    print(f"check: {ok} of {len(REVIEW_DAYS)} review documents found in the review folder with plant status lines matching reviewer_items.csv")


def main():
    OUTDIR.mkdir(parents=True, exist_ok=True)
    items = pd.read_csv(ITEMS)
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    june = m[m.date.isin(REVIEW_DAYS)]
    _, mm = detect.hourly_alerts(june)                        # hourly flags, to name the sensors in plant events
    flags = mm[mm.flag_sudden][["plant_code", "point_id", "timestamp"]]
    ev = pd.read_csv(cfg.OUT / "alerts_events.csv")
    slow = pd.read_csv(cfg.OUT / "alerts_slow.csv")
    extra = pd.concat([pd.read_csv(cfg.OUT / f) for f in ["alerts_ammonia.csv", "alerts_setpoint.csv", "alerts_ops.csv", "alerts_compressor.csv"]
                       if (cfg.OUT / f).exists()], ignore_index=True)
    changes = pd.read_csv(cfg.OUT / "setpoint_changes.csv")
    short = pd.read_csv(cfg.OUT / "short_excursions.csv") if (cfg.OUT / "short_excursions.csv").exists() else None
    check_documents(items)
    cov = pd.concat([pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_coverage.csv").assign(plant_code=p) for p in cfg.PLANTS])

    out, status_rows = [], []
    for day in REVIEW_DAYS:
        ours = our_items(day, june[june.date == day], flags, extra, slow, ev, changes, short)
        rv = items[items.review_date == day]
        # Reviewer side.
        for r in rv[rv.section.isin(FLAGGED)].itertuples():
            pts = set(split(r.points))
            hit = [o for o in ours if o["plant"] == r.plant and pts & set(o["points"])]
            # Information lines count only for what they actually say: a sensor claim needs a sensor notice, and a short
            # 15-minute reading must be within an hour of a time the reviewer names.
            def fits(o):
                if o["kind"] != "information": return True
                if r.section == "sensor": return False
                if o["rule"] == "equipment_status": return True
                times = re.findall(r"\b(\d{2}:\d{2})\b", str(r.item))
                return any(abs((pd.Timestamp(f"{day} {t}") - pd.Timestamp(f"{day} {o['time']}")).total_seconds()) <= 3600 for t in times)
            hit = [o for o in hit if fits(o)]
            if r.section == "sensor": hit = [o for o in hit if o["kind"] == "sensor fault notice"] or hit
            out.append({"date": day, "plant": r.plant, "side": "reviewer", "what": f"{r.section}: {r.item}", "points": ";".join(sorted(pts)),
                        "outcome": ("agreed (we alerted)" if any(o["status"] in NOTIFY for o in hit) else
                                    "agreed (standing item or notice)" if any(o["status"] != "information" for o in hit) else
                                    "agreed (information in review)" if hit else "missed by us"),
                        "how": "; ".join(sorted({f"{o['kind']} {o['rule']} ({o['level']}, {o['status']})" for o in hit}))})
        # Our side: notifying alerts only (what would page someone that morning).
        for o in ours:
            if o["status"] not in NOTIFY: continue
            same = rv[(rv.plant == o["plant"]) & rv.points.notna()]
            touch = same[same.points.apply(lambda x: bool(set(split(x)) & set(o["points"])))]
            flagged = touch[touch.section.isin(FLAGGED)]
            outcome = ("agreed (reviewer flagged it)" if len(flagged) else "extra (reviewer called it healthy)" if len(touch) else "extra (reviewer did not mention it)")
            out.append({"date": day, "plant": o["plant"], "side": "ours", "what": f"{o['level']} {o['kind']} {o['rule']} {o['time']}".strip(),
                        "rule": o["rule"], "hour": int(o["time"][:2]) if o["time"] else 0,
                        "points": ";".join(o["points"]), "outcome": outcome,
                        "how": " | ".join(f"{t.section}: {t.item}" for t in touch.itertuples())})
        # Plant status and data completeness.
        j = json.loads((cfg.OUT.parent / "app" / "data" / "days" / f"{day}.json").read_text())
        for p in cfg.PLANTS:
            c = cov[(cov.plant_code == p) & (cov.date == day)]
            ours_status = j["plants"][p]["status"] if c.present.any() else "No data"
            rs = rv[(rv.plant == p) & (rv.section == "status")].item
            status_rows.append({"date": day, "plant": p, "reviewer_status": rs.iloc[0] if len(rs) else "", "our_status": ours_status,
                                "reports_received": int(c.present.sum()), "reports_expected": int(len(c))})
    res = pd.DataFrame(out)
    # Cross-check: the answer key calls some of our real-June alerts "false" (they match none of its events).
    # How many of those did the reviewer flag too? (The answer key was built from operations records, which
    # have no June rows, so it is thin for June.)
    import score
    al = score.load_alerts()
    _, _, fal, fa = score.score(al)
    fa = fa[fa.date.isin(REVIEW_DAYS)]
    ours = res[res.side == "ours"]
    cross = []
    for a in fa.itertuples():
        o = ours[(ours.date == a.date) & (ours.plant == a.plant_code) & (ours.rule == a.rules) & (ours.hour == a.start_hour)]
        cross.append({"date": a.date, "plant": a.plant_code, "rule": a.rules, "points": a.points,
                      "reviewer": o.outcome.iloc[0] if len(o) else "not a notifying alert that day"})
    cross = pd.DataFrame(cross)
    cross.to_csv(OUTDIR / "answer_key_false_vs_reviewer.csv", index=False)
    st = pd.DataFrame(status_rows)
    summ = res.groupby(["date", "outcome"]).size().unstack(fill_value=0)
    res.to_csv(OUTDIR / "review_check.csv", index=False)
    summ.to_csv(OUTDIR / "review_check_summary.csv")
    st.to_csv(OUTDIR / "review_status.csv", index=False)
    pd.set_option("display.width", 250); pd.set_option("display.max_colwidth", 110); pd.set_option("display.max_rows", 500)
    print("Per review day (reviewer items: agreed / missed by us; our notifying alerts: agreed / extra):")
    print(summ.to_string())
    tot = res.groupby(["side", "outcome"]).size()
    print("\nTotals:"); print(tot.to_string())
    print("\nPlant status, reviewer vs ours:"); print(st.to_string(index=False))
    print(f"\nReal-June alerts the answer key calls false, on the 6 review days: {len(cross)}; reviewer view:")
    print(cross.reviewer.value_counts().to_string() if len(cross) else "none")
    print("\nMissed by us:"); print(res[res.outcome == "missed by us"][["date", "plant", "what"]].to_string(index=False))
    print("\nExtra from us:"); print(res[res.outcome.str.startswith("extra")][["date", "plant", "what", "points", "outcome"]].to_string(index=False))


if __name__ == "__main__":
    main()
