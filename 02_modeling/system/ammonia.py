"""Phase 1: ammonia safety rules (client deck: ammonia alarm -> Critical; PRD R7 cross-source problems).

Inputs, all known at the time:
  ammonia_detector_events_*.csv              every detector reading above background (real sensor data)
  ammonia_detector_calibration_status_*.csv  setpoints (25 ppm warning, 150 ppm alarm) and calibration due dates
  outputs/model_hourly.pkl                   receiver level (for A5)
  outputs/alerts_raw.csv                     compressor trips found by detect.py (for A7)
Rules:
  A1 reading >= 300 ppm (IDLH)                              -> Critical "immediately dangerous, evacuate"
  A2 reading >= the detector's alarm setpoint (150 ppm)     -> Critical
  A3 reading >= the detector's warning setpoint (25 ppm)    -> Attention
  A4 growing small leak at one detector: detections in the last 14 days >= 3 AND more than in the
     30 days before that                                    -> Watch
  A5 A4 plus the receiver level drifting down at the same plant -> Attention "possible ammonia loss"
  A6 calibration overdue (on or after the due date)          -> Attention for maintenance; that detector's
     readings are marked "less trusted"
  A7 compressor trip plus a detector reading at the same plant within 2 hours -> Critical "leak suspected"
Writes outputs/alerts_ammonia.csv and outputs/detector_readings.csv (each reading with its trust flag).
"""
import numpy as np
import pandas as pd
from scipy.stats import theilslopes

import config as cfg
from alert_utils import day_episodes, finish

IDLH_PPM = 300
A4_RECENT_DAYS, A4_PRIOR_DAYS, A4_MIN_COUNT = 14, 30, 3
# Receiver point per plant. Only Plant A has a point clearly named as the high-pressure receiver (HPR V1).
# Plant B's V-2 / V-4 liquid levels are not identified as the receiver in the client files, and Plant C has no
# vessel levels, so A5 can only run at Plant A until the client confirms which vessel is the receiver.
RECEIVER = {"A": "hpr_v1_level"}
# The detector log has no June rows (June is the real controller sample; the operations records cover the
# simulated months only). A4 is not judged on days whose look-back window touches June: no record is not zero leaks.
NO_DETECTOR_LOG = (pd.Timestamp("2026-06-01"), pd.Timestamp("2026-06-30"))
DAYS = pd.date_range(cfg.TRAIN[0], cfg.TEST[1], freq="D")


def load():
    ev = pd.read_csv(cfg.OPS / "ammonia_detector_events_2026-04_to_09.csv")
    cal = pd.read_csv(cfg.OPS / "ammonia_detector_calibration_status_2026-09-30.csv")
    ev["ts"] = pd.to_datetime(ev.timestamp)
    ev["day"] = ev.ts.dt.normalize()
    ev["plant_code"] = ev.plant.str[-1]
    ev = ev.merge(cal[["detector_id", "warning_ppm", "alarm_ppm", "last_calibration", "calibration_due"]], on="detector_id", how="left")
    return ev, cal


def trust(ev):
    """A reading taken on or after the detector's calibration due date (and before any newer calibration) is less trusted."""
    due = pd.to_datetime(ev.calibration_due)
    last = pd.to_datetime(ev.last_calibration)
    ev["trusted"] = ~((ev.day >= due) & (last < due))
    return ev


def receiver_drifting_down(m, plant):
    """Daily receiver level is drifting down on day d when, using only data up to d:
    the mean of the last 14 daily means is below the April-May 5th percentile of daily means,
    and the Theil-Sen slope of those 14 days is negative. Returns {day: (recent_mean, slope, p05)}."""
    pid = RECEIVER.get(plant)
    if not pid: return {}
    h = m[(m.plant_code == plant) & (m.point_id == pid) & m.usable]
    dm = h.groupby("date").value_clean.agg(["mean", "size"])
    dm = dm[dm["size"] >= 12]["mean"]                      # a day needs at least half its hours
    dm.index = pd.to_datetime(dm.index)
    train = dm[dm.index <= cfg.TRAIN[1]]
    p05 = train.quantile(0.05)
    out = {}
    for d in DAYS:
        w = dm[(dm.index > d - pd.Timedelta(days=14)) & (dm.index <= d)]
        if len(w) < 7: continue                            # not enough recent days to judge a trend
        slope = theilslopes(w.to_numpy(), (w.index - w.index[0]).days.to_numpy())[0]
        if w.mean() < p05 and slope < 0:
            out[d] = (w.mean(), slope, p05)
    return out


def rules(ev, cal, m, raw):
    rows, counts = [], {}
    # A1-A3: one alert per reading at or above a setpoint (highest rule wins).
    for r in ev.itertuples():
        if r.peak_ppm >= IDLH_PPM: rule, level, title = "A1_idlh", "Critical", "Ammonia at a dangerous level: evacuate"
        elif r.peak_ppm >= r.alarm_ppm: rule, level, title = "A2_alarm", "Critical", "Ammonia above the alarm setpoint"
        elif r.peak_ppm >= r.warning_ppm: rule, level, title = "A3_warning", "Attention", "Ammonia above the warning setpoint"
        else: continue
        rows.append({"plant_code": r.plant_code, "start": r.ts, "end": r.ts + pd.Timedelta(minutes=int(r.duration_min)),
                     "level": level, "rule": rule, "points": r.detector_id, "status": "new", "family": "ammonia", "title": title,
                     "detail": f"{r.detector_id} ({r.location}) read {r.peak_ppm:.1f} ppm for {r.duration_min} min "
                               f"(warning {r.warning_ppm:g}, alarm {r.alarm_ppm:g}, IDLH {IDLH_PPM} ppm)"
                               + ("" if r.trusted else "; detector calibration overdue, reading less trusted"),
                     "what_to_check": "Follow the ammonia emergency plan: clear the area, ventilate, use the gas kit, find the source.",
                     "owner_role": "on_call", "peak_value": r.peak_ppm})

    # A4: growing small leak at one detector (counts of detections, any size).
    a4_days = {}
    for det, g in ev.groupby("detector_id"):
        days = g.day
        for d in DAYS:
            look_from = d - pd.Timedelta(days=A4_RECENT_DAYS + A4_PRIOR_DAYS - 1)
            if look_from <= NO_DETECTOR_LOG[1] and d >= NO_DETECTOR_LOG[0]: continue
            recent = ((days > d - pd.Timedelta(days=A4_RECENT_DAYS)) & (days <= d)).sum()
            prior = ((days >= look_from) & (days <= d - pd.Timedelta(days=A4_RECENT_DAYS))).sum()
            if recent >= A4_MIN_COUNT and recent > prior:
                a4_days.setdefault(det, {})[d] = (int(recent), int(prior))
    det_info = cal.set_index("detector_id")
    a4_active = {}                                         # plant -> set of days with an active A4
    for det, dd in a4_days.items():
        p = det_info.loc[det, "plant"][-1]
        g = ev[ev.detector_id == det]
        for first, last, days in day_episodes(dd.keys(), gap_days=3):
            a4_active.setdefault(p, {}).update({d: det for d in days})
            in_ep = g[(g.day >= first) & (g.day <= last)]
            on_first = g[g.day == first]
            n0, p0 = dd[first]
            low_trust = not g[g.day == first].trusted.all() if len(on_first) else False
            rows.append({"plant_code": p, "start": on_first.ts.max() if len(on_first) else first, "end": last + pd.Timedelta(hours=23),
                         "level": "Watch", "rule": "A4_growing_leak", "points": det, "status": "new", "family": "ammonia",
                         "title": "Small ammonia readings becoming more frequent",
                         "detail": f"{det} ({det_info.loc[det, 'location']}): {n0} detections in the last 14 days vs {p0} in the 30 days before; "
                                   f"peak {in_ep.peak_ppm.max():.1f} ppm during this episode (warning {det_info.loc[det, 'warning_ppm']} ppm)"
                                   + ("; detector calibration overdue, readings less trusted" if low_trust else ""),
                         "what_to_check": "Walk the area with a handheld detector; check valves, flanges and the evaporator near this detector.",
                         "owner_role": "refrigeration_tech", "peak_value": in_ep.peak_ppm.max()})

    # A5: A4 plus the receiver level drifting down at the same plant.
    for p, active in a4_active.items():
        drift = receiver_drifting_down(m, p)
        both = sorted(d for d in active if d in drift)
        for first, last, days in day_episodes(both, gap_days=3):
            mean14, slope, p05 = drift[first]
            det = active[first]
            rows.append({"plant_code": p, "start": first, "end": last + pd.Timedelta(hours=23), "level": "Attention",
                         "rule": "A5_possible_loss", "points": f"{det},{RECEIVER[p]}", "status": "new", "family": "ammonia",
                         "title": "Possible ammonia loss: small leak readings and receiver level falling",
                         "detail": f"{det} readings are becoming more frequent while the receiver level averaged {mean14:.1f}% over the "
                                   f"last 14 days (below its April-May low of {p05:.1f}%) and is falling {abs(slope):.2f}% a day",
                         "what_to_check": "Check the receiver sight glass and charge, look for the leak near the detector, review recent oil drains and purges.",
                         "owner_role": "refrigeration_tech", "peak_value": mean14})

    # A6: calibration overdue. One alert per plant and due date, listing the detectors.
    cal = cal.assign(due=pd.to_datetime(cal.calibration_due), last=pd.to_datetime(cal.last_calibration))
    over = cal[(cal.due <= DAYS[-1]) & (cal["last"] < cal.due)]
    for (plant, due), g in over.groupby(["plant", "due"]):
        rows.append({"plant_code": plant[-1], "start": due, "end": DAYS[-1] + pd.Timedelta(hours=23), "level": "Attention",
                     "rule": "A6_calibration_overdue", "points": ",".join(g.detector_id), "status": "new", "family": "ammonia",
                     "title": "Ammonia detector calibration overdue",
                     "detail": f"{len(g)} detectors ({', '.join(g.detector_id)}) were due for calibration on {due:%Y-%m-%d} "
                               f"(last calibrated {g['last'].min():%Y-%m-%d}); their readings are marked less trusted",
                     "what_to_check": "Book the detector calibration and bump test; check the gas kit is in date.",
                     "owner_role": "maintenance_lead", "peak_value": np.nan})

    # A7: compressor trip plus a detector reading at the same plant within 2 hours.
    trips = raw[raw.rule == "comp_trip"]
    for t in trips.itertuples():
        near = ev[(ev.plant_code == t.plant_code) & ((ev.ts - t.start).abs() <= pd.Timedelta(hours=2))]
        if len(near):
            rows.append({"plant_code": t.plant_code, "start": t.start, "end": t.start, "level": "Critical", "rule": "A7_trip_with_ammonia",
                         "points": "compressors," + ",".join(sorted(near.detector_id.unique())), "status": "new", "family": "ammonia",
                         "title": "Compressor trip with ammonia detected: leak suspected",
                         "detail": f"Compressor trip at {t.start:%H:%M} and {len(near)} detector reading(s) within 2 hours (peak {near.peak_ppm.max():.1f} ppm)",
                         "what_to_check": "Treat as a possible leak at the tripped machine: clear the engine room, ventilate, isolate the compressor.",
                         "owner_role": "on_call", "peak_value": near.peak_ppm.max()})
    return getting_worse(ongoing(finish(rows)), ev)


def getting_worse(a, ev):
    """While an A4 leak issue is open, re-notify ('getting worse') when the detection rate clearly rises:
    the 14-day count is at least double, and at least 3 more than, the count at the last notification.
    A4 is raised from Watch to Attention. A matching A5 'possible ammonia loss' is re-notified at Attention;
    it is not raised to Critical, because Critical is kept for alarm-level ammonia, an empty receiver or a
    trip with no backup (client deck), and these readings stay below the 25 ppm warning."""
    if a.empty: return a
    new_rows = []
    for det, g in a[a.rule == "A4_growing_leak"].groupby("points"):
        e = ev[ev.detector_id == det]
        first, last = g.start.min().normalize(), g.end.max().normalize()
        count = lambda d: int(((e.day > d - pd.Timedelta(days=A4_RECENT_DAYS)) & (e.day <= d)).sum())
        ref_n, ref_day = count(first), first
        peak = lambda d: e[(e.day > d - pd.Timedelta(days=A4_RECENT_DAYS)) & (e.day <= d)].peak_ppm.max()
        for d in pd.date_range(first + pd.Timedelta(days=1), last):
            n = count(d)
            if n >= 2 * ref_n and n - ref_n >= 3:
                today = e[e.day == d]
                base = g.iloc[0]
                new_rows.append({**base.to_dict(), "start": today.ts.max() if len(today) else d, "end": d + pd.Timedelta(hours=23),
                                 "level": "Attention", "status": "getting worse",
                                 "detail": f"{det}: {n} detections in the last 14 days, up from {ref_n} when last notified on {ref_day:%b %d} "
                                           f"(peak {peak(d):.1f} ppm vs {peak(ref_day):.1f} ppm then; warning 25 ppm). The leak readings are getting more frequent."})
                a5 = a[(a.rule == "A5_possible_loss") & (a.plant_code == base.plant_code) & a.points.str.startswith(det)
                       & (a.start.dt.normalize() <= d) & (a.end.dt.normalize() + pd.Timedelta(days=14) >= d)]
                if len(a5):
                    b5 = a5.iloc[-1]
                    new_rows.append({**b5.to_dict(), "start": d, "end": d + pd.Timedelta(hours=23), "level": "Attention", "status": "getting worse",
                                     "detail": f"Possible ammonia loss is getting worse: {det} has {n} detections in the last 14 days (was {ref_n} on "
                                               f"{ref_day:%b %d}) and the receiver is still below its April-May low. " + b5.detail})
                ref_n, ref_day = n, d
    if new_rows:
        a = finish(pd.concat([a, pd.DataFrame(new_rows)], ignore_index=True).to_dict("records"))
    return a


def ongoing(a, within_days=14):
    """A4/A5 switch off and on while a leak keeps growing (the 'more than before' test fails once the rate is
    steady). An episode that starts within 14 days of the previous one on the same detector is the same problem:
    it is kept as a standing item instead of paging again."""
    if a.empty: return a
    a = a.sort_values("start").copy()
    for (p, rule, pts), g in a[a.rule.isin(["A4_growing_leak", "A5_possible_loss"])].groupby(["plant_code", "rule", "points"]):
        prev_end = None
        for i, r in g.iterrows():
            if prev_end is not None and (r.start - prev_end).days <= within_days:
                a.at[i, "status"] = "standing item"
            prev_end = r.end
    return a.sort_values(["plant_code", "start"]).reset_index(drop=True)


if __name__ == "__main__":
    ev, cal = load()
    ev = trust(ev)
    m = pd.read_pickle(cfg.OUT / "model_hourly.pkl")
    raw = pd.read_csv(cfg.OUT / "alerts_raw.csv", parse_dates=["start", "end"])
    a = rules(ev, cal, m, raw)
    a.to_csv(cfg.OUT / "alerts_ammonia.csv", index=False)
    ev.drop(columns=["day"]).to_csv(cfg.OUT / "detector_readings.csv", index=False)
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 140)
    print(f"detector readings: {len(ev)} (all below the 25 ppm warning: {bool((ev.peak_ppm < ev.warning_ppm).all())}; "
          f"max {ev.peak_ppm.max():.1f} ppm); less trusted: {int((~ev.trusted).sum())} readings from {ev[~ev.trusted].detector_id.nunique()} detector(s)")
    rule_names = ["A1_idlh", "A2_alarm", "A3_warning", "A4_growing_leak", "A5_possible_loss", "A6_calibration_overdue", "A7_trip_with_ammonia"]
    print("alerts per rule:", {r: int((a.rule == r).sum()) if len(a) else 0 for r in rule_names}, "| getting worse:", int((a.status == "getting worse").sum()))
    if len(a): print(a[["plant_code", "date", "end_date", "level", "rule", "status", "detail"]].to_string(index=False))
    # Checks: false A4 at Plant B engine room (east) GD-B-01 and Plant C mechanical yard GD-C-01.
    for det in ["GD-B-01", "GD-C-01"]:
        n = int(((a.rule == "A4_growing_leak") & (a.points == det)).sum()) if len(a) else 0
        print(f"check: A4 alerts at {det} = {n} (expected 0)")
