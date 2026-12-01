"""Phase 1 (+ Phase 4b for Plant B): setpoint checks.

Why: a learned normal absorbs a room that has always run warm (E11 Pre-Weigh about 7F above its 35F setpoint all
season). Comparing each room with its OWN setpoint, read from that same hour's data, keeps that visible.
Plant A: every day. Plant B: only from 2026-06-10, the first day its export carries real setpoints (before that, and in
the simulated months, every Plant B setpoint reads 0.0 and is flagged setpoint_unavailable). Plant C exports no setpoints.
Production-cycled equipment (spiral freezers) is left out: its setpoint applies only while it runs.

  setpoint_offset  a cold room or freezer whose daily mean is at least 5F above that day's setpoint on 2+ days in a
                   row -> Watch. 5F above a 35-36F cooler is 40-41F, the edge of the 41F food-safety limit; the same
                   margin is used for freezers. Days with a broken sensor reading are skipped. Gaps of up to 7 days
                   (missing exports) do not split an episode, and a new episode within 14 days of the last one on the
                   same room is a standing item, not a new page.
  setpoint changes every change of a setpoint value, with the last hour before and the first hour after, is logged.
Writes outputs/alerts_setpoint.csv and outputs/setpoint_changes.csv.
"""
import pandas as pd

import config as cfg
from alert_utils import day_episodes, finish
from detect import CYCLED, role

SETPOINTS_FROM = {"A": None, "B": "2026-06-10"}       # first day each plant's setpoints are real
MARGIN_F = {"cold_room": 5.0, "freezer": 5.0}
MIN_DAYS = 2


def load_setpoints(plant):
    h = pd.read_csv(cfg.CONTROLLER / f"Plant {plant}" / f"Plant{plant}_hourly_long.csv", low_memory=False)
    h["quality_flag"] = h.quality_flag.fillna("")
    s = h[h.is_setpoint & (h.quality_flag == "") & h.value_clean.notna()].drop_duplicates(["point_id", "timestamp"]).copy()
    if SETPOINTS_FROM[plant]: s = s[s.date >= SETPOINTS_FROM[plant]]
    s["timestamp"] = pd.to_datetime(s.timestamp)
    # Which room each setpoint belongs to, from the point inventory (Plant B names are cut short, e.g. spt_uf_3_fin_goods_fr).
    inv = pd.read_csv(cfg.CONTROLLER / f"Plant {plant}" / f"Plant{plant}_point_inventory.csv")
    by_name = inv[~inv.is_setpoint].set_index("point").point_id
    s["room"] = s.measures_point.map(by_name)
    s["plant_code"] = plant
    return s[s.room.notna()].sort_values(["point_id", "timestamp"])


def changes(s):
    s = s.copy()
    s["old"] = s.groupby("point_id").value_clean.shift()
    s["last_hour_before"] = s.groupby("point_id").timestamp.shift()
    c = s[s.old.notna() & (s.value_clean != s.old)]
    out = c[["plant", "point_id", "point", "room", "last_hour_before", "timestamp", "old", "value_clean"]].rename(
        columns={"timestamp": "first_hour_after", "value_clean": "new"})
    gap = (out.first_hour_after - out.last_hour_before) > pd.Timedelta(hours=1)
    out["note"] = ["changed while no data was recorded (exact time unknown)" if g else "changed at this hour" for g in gap]
    return out.reset_index(drop=True)


def offsets(s, m, plant):
    rows = []
    r = m[(m.plant_code == plant) & m.usable].copy()
    r["role"] = [role(plant, i, u) for i, u in zip(r.point_id, r.unit)]
    r = r[r.role.isin(MARGIN_F) & ~r.point_id.map(lambda i: (plant, i) in CYCLED)]
    j = r.merge(s[["room", "timestamp", "value_clean"]].rename(columns={"room": "point_id", "value_clean": "setpoint"}),
                on=["point_id", "timestamp"], how="inner")
    j["above"] = j.value_clean - j.setpoint
    day = j.groupby(["point_id", "point", "role", "date"]).agg(mean=("value_clean", "mean"), setpoint=("setpoint", "median"),
                                                               above=("above", "mean"), hours=("above", "size")).reset_index()
    day = day[day.hours >= 12]                                       # a day needs at least half its hours
    for (pid, name, rl), g in day.groupby(["point_id", "point", "role"]):
        g = g.sort_values("date").reset_index(drop=True)
        hot = g.above >= MARGIN_F[rl]
        # 2+ days in a row (consecutive days with data) above the margin.
        run_id = (hot != hot.shift()).cumsum()
        ok_pos = [i for _, rg in g[hot].groupby(run_id[hot]) if len(rg) >= MIN_DAYS for i in rg.index]
        # Gaps are counted in days WITH data: a missing export is not evidence that the room recovered
        # (never fill gaps, in either direction). Position i is the i-th day with data for this room.
        pos_as_day = pd.Timestamp("2000-01-01") + pd.to_timedelta(ok_pos, unit="D")
        prev_end = None
        for p_first, p_last, _ in day_episodes(pos_as_day, gap_days=7):
            i0, i1 = (p_first - pd.Timestamp("2000-01-01")).days, (p_last - pd.Timestamp("2000-01-01")).days
            first, last = pd.Timestamp(g.date[i0]), pd.Timestamp(g.date[i1])
            e = g.loc[i0:i1]
            status = "standing item" if prev_end is not None and i0 - prev_end <= 14 else "new"
            prev_end = i1
            rows.append({"plant_code": plant, "start": first, "end": last + pd.Timedelta(hours=23), "level": "Watch",
                         "rule": "setpoint_offset", "points": pid, "status": status, "family": "setpoint",
                         "title": "Room running above its own setpoint",
                         "detail": f"{name} averaged {e['mean'].iloc[0]:.1f}F on {first:%b %d} against its {e.setpoint.iloc[0]:g}F setpoint "
                                   f"({e.above.iloc[0]:+.1f}F); {e.above.mean():+.1f}F on average over {len(e)} days with data",
                         "what_to_check": "Check the room's thermostat and evaporator, and confirm the setpoint is the one intended.",
                         "owner_role": "refrigeration_tech", "peak_value": e.above.max()})
    return finish(rows), day


if __name__ == "__main__":
    m = pd.read_pickle(cfg.OUT / "model_hourly.pkl")
    chs, alerts, days = [], [], []
    for plant in SETPOINTS_FROM:
        s = load_setpoints(plant)
        chs.append(changes(s))
        a_p, d_p = offsets(s, m, plant)
        alerts.append(a_p); days.append(d_p.assign(plant_code=plant))
    ch = pd.concat(chs, ignore_index=True)
    ch.to_csv(cfg.OUT / "setpoint_changes.csv", index=False)
    a = pd.concat([x for x in alerts if len(x)], ignore_index=True)
    day = pd.concat(days, ignore_index=True)
    a.to_csv(cfg.OUT / "alerts_setpoint.csv", index=False)
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 140)
    print("setpoint changes:"); print(ch.to_string(index=False))
    print(f"\nsetpoint_offset alerts: {len(a)} ({int((a.status == 'new').sum()) if len(a) else 0} new)")
    if len(a): print(a[["plant_code", "date", "end_date", "points", "status", "detail"]].to_string(index=False))
    print("\nmean daily offset from setpoint, cold rooms and freezers (F):")
    print(day.groupby(["plant_code", "point_id"]).above.agg(["mean", "size"]).round(1).sort_values("mean", ascending=False).to_string())
    # Checks against known values: UF-3 / UF-4 went 18 -> 10F at 20:00 on 06-04 and were back at 18F by 06-09.
    for pid in ["spt_uf_3_qfm", "spt_uf_4_qfm"]:
        c = ch[(ch.point_id == pid) & (ch.plant == "Plant A")]
        ok = (len(c) == 2 and c.old.iloc[0] == 18 and c.new.iloc[0] == 10 and str(c.first_hour_after.iloc[0]) == "2026-06-04 20:00:00"
              and c.new.iloc[1] == 18 and str(c.first_hour_after.iloc[1]).startswith("2026-06-09"))
        print(f"check {pid}: 18->10F at 2026-06-04 20:00 and back to 18F by 06-09: {'OK' if ok else 'DIFFERENT'}")
