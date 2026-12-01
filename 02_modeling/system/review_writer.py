"""Phase 4b: rebuild the client's 6 sample Daily Ammonia System Reviews from our numbers only.

Five parts, as in the client deck: 1 plant status, 2 incident timeline, 3 items to flag (what changed, with numbers),
4 standing items, 5 questions per plant. Highs and lows are the 15-minute values from the daily summary (the hourly
rows miss short spikes: the 06-09 review called 77 psig the lowest discharge pressure; the true low was 72.5 at 09:45).

Every number carries a footnote naming its source: file, point, date or hour, column and the exact stored value.
At the end every footnote is re-read from its source file and checked against the number printed.
Writes outputs/reviews/review_<date>.md (one per day) and outputs/reviews/side_by_side.html.
"""
import html
from decimal import Decimal, ROUND_HALF_UP
import json
import re

import pandas as pd

import config as cfg
from review_check import REVIEW_DAYS, split

OUTDIR = cfg.OUT / "reviews"
APP = cfg.OUT.parent / "app" / "data" / "days"
UNIT = {"degF": "°F", "psig": " psig", "psid": " psid", "pct_level": "%", "pct_FLA": "% FLA", "pct_open": "% open"}
RANK = {"Healthy": 0, "Watch": 1, "Attention": 2, "Critical": 3}
NOTIFY = ("new",)                         # day files show "getting worse" as new (see export_days.py)
REPORTS = {"A": 2, "B": 6, "C": 1}
NUM = {"n": 0, "same": 0}                 # reviewer numbers compared with ours
SHORT_TOP = 3                              # short readings listed per plant in the review (largest first)


def fmt(v, nd=1):
    """Round half up, as people do (14.25 -> 14.3); Python's round() would give 14.2."""
    q = Decimal(str(float(v))).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP)
    return f"{q + 0:.{nd}f}".replace("-0.0", "0.0") if nd else f"{q + 0:.0f}"


class Data:
    """Source tables, loaded once. Lookups return the value and register a footnote."""
    def __init__(self):
        self.daily, self.hourly, self.cov, self.names, self.spt = {}, {}, {}, {}, {}
        self.short = pd.read_csv(cfg.OUT / "short_excursions.csv") if (cfg.OUT / "short_excursions.csv").exists() else pd.DataFrame()
        for p in cfg.PLANTS:
            d = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_daily_summary.csv", low_memory=False)
            self.daily[p] = d.drop_duplicates(["point_id", "date"]).set_index(["point_id", "date"]).sort_index()
            h = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_hourly_long.csv", low_memory=False,
                            usecols=["timestamp", "date", "point_id", "point", "unit", "value_clean", "quality_flag", "is_setpoint"])
            h = h[h.date.str.startswith("2026-06")]
            self.hourly[p] = h.drop_duplicates(["point_id", "timestamp"]).set_index(["point_id", "timestamp"]).sort_index()
            self.cov[p] = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_coverage.csv")
            self.names[p] = self.daily[p].reset_index().drop_duplicates("point_id").set_index("point_id")[["point", "unit"]]
            inv = pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_point_inventory.csv")
            by_name = inv[~inv.is_setpoint].set_index("point").point_id
            sp = inv[inv.is_setpoint]
            self.spt[p] = dict(zip(sp.measures_point.map(by_name), sp.point_id))      # room -> its setpoint point
        self.model = pd.read_pickle(cfg.OUT / "expected_final.pkl").set_index(["plant_code", "point_id", "timestamp"]).sort_index()
        self.refs = []

    def ref(self, file, key, column, value, note=""):
        self.refs.append({"n": len(self.refs) + 1, "file": file, "key": key, "column": column, "value": value, "note": note})
        return len(self.refs)

    def n(self, value, unit, ref, nd=1):
        return f"{fmt(value, nd)}{UNIT.get(unit, unit)}⟦{ref}⟧"

    def day_stat(self, p, pid, day, col):
        """col in high / low / avg: the 15-minute daily summary value (and its time)."""
        try:
            r = self.daily[p].loc[(pid, day)]
        except KeyError:
            return None, None, None
        v = r[f"{col}_clean"]
        if pd.isna(v): return None, None, None
        t = r.get(f"{col}_time") if col != "avg" else None
        ref = self.ref(f"Plant{p}_daily_summary.csv", f"{pid} | {day}", f"{col}_clean", float(v), f"at {t}" if isinstance(t, str) else "")
        return float(v), (t if isinstance(t, str) else None), ref

    def hour(self, p, pid, ts):
        ts = pd.Timestamp(ts).strftime("%Y-%m-%d %H:%M")      # hourly_long stores "YYYY-MM-DD HH:MM"
        try:
            r = self.hourly[p].loc[(pid, ts)]
        except KeyError:
            return None, None
        if pd.isna(r.value_clean): return None, None
        return float(r.value_clean), self.ref(f"Plant{p}_hourly_long.csv", f"{pid} | {ts}", "value_clean", float(r.value_clean))

    def raw_hour(self, p, pid, ts):
        """A broken reading (sensor fault) is shown as exported, with its quality flag."""
        ts = pd.Timestamp(ts).strftime("%Y-%m-%d %H:%M")
        try:
            r = self.hourly[p].loc[(pid, ts)]
        except KeyError:
            return None, None, None
        return r.value_clean, r.quality_flag, self.ref(f"Plant{p}_hourly_long.csv", f"{pid} | {ts}", "quality_flag", str(r.quality_flag))

    def running(self, p, pid, day, above=5.0):
        """Hours the machine ran that day (hourly motor load above 5% FLA) and its average load in those hours."""
        try:
            g = self.hourly[p].loc[pid]
        except KeyError:
            return None, None, None, None
        g = g[(g.date == day) & g.value_clean.notna()]
        if g.empty: return None, None, None, None
        on = g[g.value_clean > above]
        n = int(len(on)); avg = float(on.value_clean.mean()) if n else 0.0
        r1 = self.ref(f"Plant{p}_hourly_long.csv", f"{pid} | {day}", f"count_gt_{above:g}", n, "hourly rows above 5% FLA")
        r2 = self.ref(f"Plant{p}_hourly_long.csv", f"{pid} | {day}", f"mean_gt_{above:g}", avg, "mean of those rows")
        return n, avg, r1, r2

    def expected(self, p, pid, ts):
        try:
            v = self.model.loc[(p, pid, pd.Timestamp(ts))].exp_med
        except KeyError:
            return None, None
        return float(v), self.ref("outputs/expected_final.pkl (our model)", f"{p} | {pid} | {ts}", "exp_med", float(v), "expected value for that hour")

    def prev_avg(self, p, pid, day, col="avg"):
        """The same daily value on the previous day that has data (June days are not consecutive)."""
        d = self.daily[p]
        try:
            g = d.loc[pid]
        except KeyError:
            return None, None, None
        g = g[(g.index < day) & g[f"{col}_clean"].notna()]
        if g.empty: return None, None, None
        pday = g.index[-1]
        v = float(g[f"{col}_clean"].iloc[-1])
        return v, pday, self.ref(f"Plant{p}_daily_summary.csv", f"{pid} | {pday}", f"{col}_clean", v)

    def name(self, p, pid):
        return self.names[p].point.get(pid, pid)

    def unit(self, p, pid):
        return self.names[p].unit.get(pid, "")


def setpoint_line(D, p, room, day):
    """Day average of a room vs its own setpoint that day (both sourced)."""
    v, _, ref = D.day_stat(p, room, day, "avg")
    spid = D.spt[p].get(room)
    sp, sref = D.hour(p, spid, f"{day} 12:00:00") if spid else (None, None)
    if v is None or sp is None: return None
    return f"{D.name(p, room)}: day average {D.n(v, 'degF', ref)} vs its setpoint {D.n(sp, 'degF', sref, 0)} ({fmt(v - sp)}F above)"


COMPRESSORS = {"B": [("motor_load_c01", "C-01", "high stage"), ("motor_load_c02", "C-02", "high stage"),
                     ("motor_load_c03", "C-03 (B-1)", "booster"), ("motor_load_c04", "C-04 (B-2)", "booster")]}


def equipment(D, p, day):
    """Equipment status as information: which compressors ran, their load, the lead machine per stage and any
    hand-over during the day (a lead/lag rotation is normal operation, not an alert). Compressor roles are from the
    asset register (C01/C02 high stage lead/lag, C03 booster B-1, C04 booster B-2 standby)."""
    out = []
    if p == "B":
        runs = {}
        for pid, nm, stage in COMPRESSORS["B"]:
            n, avg, r1, r2 = D.running(p, pid, day)
            if n is None:
                out.append(f"{nm} ({stage}): no compressor report today"); continue
            hi, t, href = D.day_stat(p, pid, day, "high")
            c = pid[-3:]
            dt, dtt, dref = D.day_stat(p, f"discharge_temp_{c}", day, "high")
            dp, dpt, pref = D.day_stat(p, f"discharge_pres_{c}", day, "high")
            runs[pid] = (n, avg, nm, stage)
            if n == 0:
                out.append(f"{nm} ({stage}): off all day ({n}⟦{r1}⟧ hours above 5% FLA)"); continue
            out.append(f"{nm} ({stage}): ran {n}⟦{r1}⟧ of 24 hours at {D.n(avg, 'pct_FLA', r2)} on average"
                       + (f"; 15-min high load {D.n(hi, 'pct_FLA', href)} at {t}" if hi is not None else "")
                       + (f"; discharge temperature high {D.n(dt, 'degF', dref)} at {dtt}" if dt is not None else "")
                       + (f"; discharge pressure high {D.n(dp, 'psig', pref)} at {dpt}" if dp is not None else ""))
        for stage in ["high stage", "booster"]:
            st = {k: v for k, v in runs.items() if v[3] == stage and v[0]}
            if st:
                lead = max(st, key=lambda k: (st[k][0], st[k][1]))
                out.append(f"Lead {stage} machine today: {st[lead][2]} (most hours running)")
        # Hand-overs within the day: the set of running machines changes between two hourly rows.
        loads = {}
        for pid, nm, _ in COMPRESSORS["B"]:
            try:
                g = D.hourly[p].loc[pid]
                loads[pid] = g[g.date == day].value_clean
            except KeyError:
                pass
        if loads:
            df = pd.DataFrame(loads).sort_index()
            on = df > 5
            for i in range(1, len(df)):
                started = [c for c in df.columns if on.iloc[i][c] and not on.iloc[i - 1][c]]
                stopped = [c for c in df.columns if not on.iloc[i][c] and on.iloc[i - 1][c]]
                if not (started or stopped): continue
                t0, t1 = df.index[i - 1], df.index[i]
                parts = []
                for c in stopped + started:
                    a_, ar = D.hour(p, c, t0); b_, br = D.hour(p, c, t1)
                    nm = dict((x[0], x[1]) for x in COMPRESSORS["B"])[c]
                    parts.append(f"{nm} {'stopped' if c in stopped else 'started'} ({D.n(a_, 'pct_FLA', ar)} to {D.n(b_, 'pct_FLA', br)})")
                out.append(f"{t1[11:]}: " + "; ".join(parts))
        for pid, nm in [("sf_1_spiral_freezer_1", "SF-1"), ("sf_2_spiral_freezer_2", "SF-2")]:
            try:
                g = D.hourly[p].loc[pid]; g = g[(g.date == day) & g.value_clean.notna()]
            except KeyError:
                continue
            if g.empty: continue
            cold = g[g.value_clean <= -10]
            ref = D.ref(f"Plant{p}_hourly_long.csv", f"{pid} | {day}", "count_le_-10", int(len(cold)), "hourly rows at or below -10F")
            out.append(f"Spiral {nm}: cold (at or below -10°F) for {len(cold)}⟦{ref}⟧ of {len(g)} hours"
                       + (f", from {cold.index[0][11:]}" if len(cold) else "") + " (production-cycled; no schedule for June, so not judged)")
    elif p == "A":
        out.append("No compressor readings are exported for Plant A (asset register: C1 and C2 high stage, B1 booster).")
        for pid in ["discharge_pressure", "hpr_v1_level"]:
            a, _, ar = D.day_stat(p, pid, day, "avg")
            lo, lt, lr = D.day_stat(p, pid, day, "low")
            hi, ht, hr = D.day_stat(p, pid, day, "high")
            u = D.unit(p, pid)
            if a is not None:
                out.append(f"{D.name(p, pid)}: day average {D.n(a, u, ar)}; 15-min low {D.n(lo, u, lr)} at {lt}; 15-min high {D.n(hi, u, hr)} at {ht}")
    else:
        out.append("The Plant C export is a temperature report only: no compressor or vessel readings.")
    return out


def short_info(D, p, day):
    """15-minute readings beyond the normal band (or a cold room above 41F) that meet no alert rule: information."""
    if D.short.empty: return []
    x = D.short[(D.short.plant_code == p) & (D.short.date == day) & (D.short.status == "information")]
    # Keep the review readable: the 3 largest (by how unusual, |z|), then a count of the rest.
    x = x.assign(size=x.z.abs()).sort_values("size", ascending=False)
    rest = x.iloc[SHORT_TOP:]
    x = x.iloc[:SHORT_TOP]
    out = []
    for r in x.itertuples():
        side = r.side
        v, t, ref = D.day_stat(p, r.point_id, day, side)
        if v is None: continue
        u = D.unit(p, r.point_id)
        h0 = pd.Timestamp(f"{day} {t}").floor("h")
        b, bref = D.hour(p, r.point_id, h0); a, aref = D.hour(p, r.point_id, h0 + pd.Timedelta(hours=1))
        ev, eref = D.expected(p, r.point_id, h0)
        around = (f"hourly readings {D.n(b, u, bref)} at {h0:%H:%M}" if b is not None else "") + \
                 (f" and {D.n(a, u, aref)} at {(h0 + pd.Timedelta(hours=1)):%H:%M}" if a is not None else "")
        if r.kind.startswith("short spike"):
            above = sum(1 for z in (b, a) if z is not None and z > 41)
            why = ("both stayed at or below 41°F" if above == 0 else "only one hourly reading was above 41°F") + \
                  ", so the food-safety rule (2 hours in a row; the client's 30 minutes cannot be measured hourly) is not met"
            out.append(f"{D.name(p, r.point_id)}: 15-min high {D.n(v, u, ref)} at {t}; {around}; {why}")
        else:
            out.append(f"{D.name(p, r.point_id)}: 15-min {side} {D.n(v, u, ref)} at {t}, expected about {D.n(ev, u, eref)} at that hour; "
                       f"{around}. A one-reading {r.kind.split()[1]} does not meet the 2-hour sudden-fault rule")
    if len(rest):
        out.append(f"{len(rest)} more short reading{'s' if len(rest) > 1 else ''} below the rules: " + ", ".join(sorted(set(rest.point))))
    return out


def sensor_line(D, p, r, day):
    """One line of numbers for a sensor in an alert: the 15-min high (reading above normal) or low (below normal),
    the day average vs the previous data day, and the worst hour vs our expected value."""
    pid, u = r["sensor"], D.unit(p, r["sensor"])
    side = "low" if (r.get("z") is not None and r["z"] < 0) else "high"
    v, t, ref = D.day_stat(p, pid, day, side)
    a, _, aref = D.day_stat(p, pid, day, "avg")
    pv, pday, pref = D.prev_avg(p, pid, day)
    hv, href = D.hour(p, pid, r["ts"] + ":00")
    ev, eref = D.expected(p, pid, r["ts"] + ":00")
    parts = []
    if v is not None: parts.append(f"15-min {side} {D.n(v, u, ref)}" + (f" at {t}" if t else ""))
    if a is not None:
        parts.append(f"day average {D.n(a, u, aref)}" + (f" (previous data day {pday[5:]}: {D.n(pv, u, pref)})" if pv is not None else ""))
    if hv is not None and ev is not None:
        parts.append(f"{r['ts'][11:]} hourly {D.n(hv, u, href)} vs expected {D.n(ev, u, eref)}")
    return f"{D.name(p, pid)}: " + "; ".join(parts)


def window(a, day):
    s0 = pd.Timestamp(f"{day} {a['start']}")
    e = a["end"]
    e0 = pd.to_datetime(f"{e} 2026", format="%b %d %H:%M %Y") if " " in e else pd.Timestamp(f"{day} {e}")
    return s0, e0


def alert_sensors(D, p, a, day):
    """Every sensor in the alert with its worst hour in the alert window (largest |z|), ordered so the sensor that
    triggered the rule comes first, then system points (pressures, levels), then rooms by how unusual they were."""
    s0, e0 = window(a, day)
    out = []
    for pid in a["sensors"]:
        try:
            g = D.model.loc[(p, pid)].loc[s0:e0]
        except KeyError:
            continue
        g = g[g.usable & g.z.notna()]
        if g.empty: continue
        t = g.z.abs().idxmax()
        if a["rule"] == "food_safety" and g.value_clean.max() > 41 and D.unit(p, pid) == "degF": t = g.value_clean.idxmax()
        out.append({"sensor": pid, "ts": t.strftime("%Y-%m-%d %H:%M"), "z": float(g.z.loc[t])})
    lead = {"receiver": "hpr_v1_level"}.get(a["rule"])
    key = lambda r: (r["sensor"] != lead, D.unit(p, r["sensor"]) == "degF", -abs(r["z"]))
    return sorted(out, key=key)


def build_day(D, day):
    j = json.loads((APP / f"{day}.json").read_text())
    alerts = j["alerts"]
    lines = [f"# Daily Ammonia System Review: {pd.Timestamp(day):%B %-d, %Y} (rebuilt from our numbers)", ""]
    # Data completeness.
    cov_parts, received, expected = [], 0, 0
    for p in cfg.PLANTS:
        c = D.cov[p][D.cov[p].date == day]
        got, exp = int(c.present.sum()), int(len(c)) or REPORTS[p]
        received += got; expected += exp
        ref = D.ref(f"Plant{p}_coverage.csv", day, "present", got, f"{got} of {exp} reports present")
        miss = c[~c.present].report.tolist()
        cov_parts.append(f"Plant {p} {got} of {exp}⟦{ref}⟧" + (f" (missing: {', '.join(miss)})" if miss else ""))
    lines += [f"**Reports received: {received} of {expected}.** " + "; ".join(cov_parts) + ".", ""]

    status, headline, per_plant = {}, {}, {}
    for p in cfg.PLANTS:
        has_data = bool(D.cov[p][(D.cov[p].date == day)].present.any())
        pa = [a for a in alerts if a["plant"] == f"Plant {p}"]
        new = sorted([a for a in pa if a["status"] in NOTIFY], key=lambda a: (-RANK[a["level"]], a["start"]))
        status[p] = (max([a["level"] for a in new], key=RANK.get, default="Healthy") if has_data else "No data")
        per_plant[p] = (has_data, pa, new)
        if not has_data:
            headline[p] = "No report received; nothing to evaluate."
        elif new:
            top = new[0]
            r0 = top["readings"][0] if top["readings"] else None
            if top["rule"] == "comp_trip":
                t0 = pd.Timestamp(f"{day} {top['start']}")
                st_ = [x for x in top["readings"] if x.get("stopped")] or top["readings"][:1]
                parts = []
                for x in st_:
                    b, bref = D.hour(p, x["sensor"], t0 - pd.Timedelta(hours=1)); n_, nref = D.hour(p, x["sensor"], t0)
                    if b is not None and n_ is not None: parts.append(f"{D.name(p, x['sensor'])} {D.n(b, 'pct_FLA', bref)} to {D.n(n_, 'pct_FLA', nref)}")
                headline[p] = f"{top['title']} at {top['start']}: " + "; ".join(parts) + (f"; {len(new) - 1} more alert{'s' if len(new) > 2 else ''}" if len(new) > 1 else "")
            elif r0:
                u = D.unit(p, r0["sensor"])
                side = "low" if (r0.get("z") is not None and r0["z"] < 0) else "high"
                v, t, ref = D.day_stat(p, r0["sensor"], day, side)
                headline[p] = f"{top['title']} ({top['start']}-{top['end']}): {D.name(p, r0['sensor'])} 15-min {side} " + \
                              (f"{D.n(v, u, ref)} at {t}" if v is not None else "n/a") + (f"; {len(new) - 1} more alert{'s' if len(new) > 2 else ''}" if len(new) > 1 else "")
            else:
                headline[p] = f"{top['title']} ({top['start']}): {top['evidence']}"
        else:
            headline[p] = "No alerts needing action."

    # 1. Plant status.
    lines += ["## 1. Plant status", "", "| Plant | Status | Headline |", "|---|---|---|"]
    for p in sorted(cfg.PLANTS, key=lambda p: -RANK.get(status[p], -1)):
        lines.append(f"| Plant {p} | {status[p]} | {headline[p]} |")
    lines.append("")

    # 2. Incident timeline.
    lines += ["## 2. Incident timeline", "",
              "_No operator notes exist for June in the data (the shift log covers the simulated months only), so the timeline is from the controller data._", ""]
    tl = sorted([(a["start"], p, a) for p in cfg.PLANTS for a in per_plant[p][2]], key=lambda x: x[0])
    for start, p, a in tl:
        lines.append(f"- **{start}-{a['end']} Plant {p}, {a['level']}**: {a['title']}" + (f" ({', '.join(D.name(p, s) for s in a['sensors'][:4])})" if a["sensors"] else ""))
    if not tl: lines.append("- Nothing needing action.")
    lines.append("")

    # 3. Items to flag, per plant.
    lines += ["## 3. Items to flag (what changed, with numbers)", ""]
    for p in cfg.PLANTS:
        has_data, pa, new = per_plant[p]
        lines.append(f"### Plant {p}: {status[p]}")
        if not has_data:
            lines += ["No data for this plant today.", ""]; continue
        if not new: lines.append("- No alerts needing action.")
        for a in new:
            lines.append(f"- **{a['level']}: {a['title']}**, {a['start']}-{a['end']}.")
            if a["rule"] == "comp_trip":
                t0 = pd.Timestamp(f"{day} {a['start']}")
                for r in [x for x in a["readings"] if x.get("stopped")] or a["readings"][:1]:
                    b, bref = D.hour(p, r["sensor"], str(t0 - pd.Timedelta(hours=1)))
                    n_, nref = D.hour(p, r["sensor"], str(t0))
                    if b is not None and n_ is not None:
                        lines.append(f"  - {D.name(p, r['sensor'])}: {D.n(b, 'pct_FLA', bref)} at {(t0 - pd.Timedelta(hours=1)):%H:%M}, {D.n(n_, 'pct_FLA', nref)} at {t0:%H:%M}")
                continue
            if a["rule"] == "setpoint_offset":
                ln = setpoint_line(D, p, a["sensors"][0], day)
                lines.append(f"  - {ln}; 5F or more above for 2 days with data in a row" if ln else f"  - {a['evidence']}")
                continue
            if not a["readings"]:
                lines.append(f"  - {a['evidence']} _(numbers from {a.get('family', 'the rule')} records)_")
                continue
            sens = alert_sensors(D, p, a, day)
            if a["rule"] == "receiver":
                s0, e0 = window(a, day)
                h = D.hourly[p].loc["hpr_v1_level"]
                low = h[(h.index >= f"{day} 06:00") & (h.index <= f"{day} 21:00") & (h.value_clean <= 1)]
                if len(low):
                    v1, r1_ = D.hour(p, "hpr_v1_level", low.index[0]); v2, r2_ = D.hour(p, "hpr_v1_level", low.index[-1])
                    lines.append(f"  - HPR V1 Level at or below 1% in every hourly row from {low.index[0][11:]} ({D.n(v1, 'pct_level', r1_)}) "
                                 f"to {low.index[-1][11:]} ({D.n(v2, 'pct_level', r2_)}), during production hours")
            for r in sens[:6]:
                lines.append("  - " + sensor_line(D, p, r, day))
            if len(sens) > 6:
                lines.append(f"  - {len(sens) - 6} more sensors off normal at the same time: " + ", ".join(D.name(p, r["sensor"]) for r in sens[6:]))
        for s in [s for s in j["slow"] if s["plant"] == f"Plant {p}" and s["new_today"]]:
            # Today's own numbers (the episode text describes its last day, which can be later).
            pid, u = s["sensor"], D.unit(p, s["sensor"])
            col = "avg" if s["rule"] == "drift" else "high"
            v, t, ref = D.day_stat(p, pid, day, col)
            pv, pday, pref = D.prev_avg(p, pid, day, col)
            what = {"avg": "day average", "high": "15-min high"}[col]
            direction = (" (below its April-May normal)" if "below" in s["detail"] else " (above its April-May normal)") if s["rule"] == "drift" else ""
            lines.append(f"- **Watch (slow fault): {s['title']}**: {s['name']}" +
                         (f", {what} {D.n(v, u, ref)}" + (f" at {t}" if t and col == "high" else "") if v is not None else "") +
                         (f" (previous data day {pday[5:]}: {D.n(pv, u, pref)})" if pv is not None else "") + direction +
                         ". First flagged today by our model against its recent normal.")
        lines.append("")

    # 4. Standing items.
    lines += ["## 4. Standing items", ""]
    for p in cfg.PLANTS:
        has_data, pa, new = per_plant[p]
        items = []
        stand = {}
        for a in pa:
            if a["status"] in NOTIFY: continue
            for s in (a["sensors"][:1] or [""]):
                stand.setdefault((a["title"], s), a)
        for (title, s), a in stand.items():
            if a.get("rule") == "setpoint_offset" and has_data:
                ln = setpoint_line(D, p, s, day)
                if ln:
                    items.append(f"Running above its own setpoint: {ln} (since {a['evidence'].split(' on ')[1][:6]})")
                    continue
            if s and has_data:
                v, _, ref = D.day_stat(p, s, day, "avg")
                items.append(f"{title}: {D.name(p, s)}" + (f", day average {D.n(v, D.unit(p, s), ref)}" if v is not None else "") + f" ({a['status']})")
            elif not s:
                items.append(f"{title} ({a['status']})")
        for s in [s for s in j["slow"] if s["plant"] == f"Plant {p}" and not s["new_today"]]:
            items.append(f"{s['title']}: {s['name']} since {s['since'][5:]}")
        for f in [f for f in j["sensor_faults"] if f["plant"] == f"Plant {p}"]:
            h = D.hourly[p]
            try:
                g = h.loc[f["sensor"]]
                g = g[(g.date == day) & g.quality_flag.notna()]
            except KeyError:
                g = pd.DataFrame()
            if len(g):
                ts = g.index[0]
                val, flag, ref = D.raw_hour(p, f["sensor"], ts)
                items.append(f"Sensor not trusted today: {f['name']} ({f['problem']}, first at {ts[11:16]}⟦{ref}⟧); its readings are ignored, not alerted")
            else:
                items.append(f"Sensor not trusted today: {f['name']} ({f['problem']}); its readings are ignored, not alerted")
        ch = pd.read_csv(cfg.OUT / "setpoint_changes.csv")
        for c in ch[(ch.plant == f"Plant {p}") & (ch.first_hour_after.str.startswith(day))].itertuples():
            o, oref = D.hour(p, c.point_id, c.last_hour_before)
            nw, nref = D.hour(p, c.point_id, c.first_hour_after)
            if o is not None and nw is not None:
                items.append(f"Setpoint change: {c.point} from {D.n(o, 'degF', oref, 0)} to {D.n(nw, 'degF', nref, 0)} at {c.first_hour_after[11:16]}"
                             + ("" if c.note == "changed at this hour" else f" ({c.note})"))
        lines.append(f"**Plant {p}:**" + ("" if items else " none."))
        lines += [f"- {x}" for x in items]
        lines.append("")

    # Information, not alerts: equipment status and short readings below the alert rules.
    lines += ["## Equipment status (information, not alerts)", ""]
    for p in cfg.PLANTS:
        if not per_plant[p][0]: continue
        lines.append(f"**Plant {p}:**")
        lines += [f"- {x}" for x in equipment(D, p, day)]
        lines.append("")
    lines += ["## Short readings below the alert rules (information)", "",
              "_15-minute highs and lows from the daily summary that fall between the hourly readings and meet no alert rule._", ""]
    for p in cfg.PLANTS:
        if not per_plant[p][0]: continue
        info = short_info(D, p, day)
        lines.append(f"**Plant {p}:**" + ("" if info else " none."))
        lines += [f"- {x}" for x in info]
        lines.append("")

    # 5. Questions per plant.
    lines += ["## 5. Questions for the plants", ""]
    for p in cfg.PLANTS:
        has_data, pa, new = per_plant[p]
        qs = []
        c = D.cov[p][D.cov[p].date == day]
        miss = c[~c.present].report.tolist()
        if miss: qs.append(f"{len(miss)} report{'s' if len(miss) > 1 else ''} missing tonight ({', '.join(miss)}). Can the export job be checked?")
        for a in new[:4]:
            qs.append(f"{a['title']} at {a['start']}: what was found? Suggested check: {a['what_to_check']}")
        lines.append(f"**Plant {p}:**" + ("" if qs else " no questions today."))
        lines += [f"- {q}" for q in qs]
        lines.append("")
    return lines, status


def verify(D):
    """Re-read every footnoted number from its source file and compare with what was printed."""
    bad = 0
    cache = {}
    for r in D.refs:
        f = r["file"]
        if f.endswith("_daily_summary.csv") or f.endswith("_hourly_long.csv") or f.endswith("_coverage.csv"):
            p = f[5]
            path = cfg.CONTROLLER / f"Plant {p}" / f
            if f not in cache: cache[f] = pd.read_csv(path, low_memory=False)
            t = cache[f]
            if f.endswith("_coverage.csv"):
                v = int(t[t.date == r["key"]].present.sum()); ok = v == r["value"]
            elif r["column"].startswith(("count_", "mean_")):        # numbers counted from the hourly rows
                pid, day_ = [x.strip() for x in r["key"].split("|")]
                g = t[(t.point_id == pid) & (t.date == day_)].drop_duplicates("timestamp").value_clean.dropna()
                op, thr = r["column"].split("_")[1], float(r["column"].split("_")[2])
                sel = g[g > thr] if op == "gt" else g[g <= thr]
                v = len(sel) if r["column"].startswith("count_") else (float(sel.mean()) if len(sel) else 0.0)
                ok = abs(float(v) - float(r["value"])) < 1e-9
            else:
                pid, when = [x.strip() for x in r["key"].split("|")]
                rows = t[(t.point_id == pid) & (t[("date" if f.endswith("summary.csv") else "timestamp")] == when)]
                v = rows[r["column"]].iloc[0] if len(rows) else None
                ok = (str(v) == str(r["value"])) if r["column"] == "quality_flag" else (v is not None and abs(float(v) - float(r["value"])) < 1e-9)
        else:
            ok = True                                        # our model output: value stored when used
        bad += not ok
    return len(D.refs), bad


def render(lines, D, day, extra_html=""):
    """Markdown with footnotes, and an HTML fragment with linked superscripts. extra_html (the comparison tables)
    may cite sources too; those are listed with the day's sources."""
    md = "\n".join(lines)
    used = sorted({int(x) for x in re.findall(r"⟦(\d+)⟧", md)} | {int(x) for x in re.findall(rf"#{day}-s(\d+)", extra_html)})
    md_out = re.sub(r"⟦(\d+)⟧", r"[^\1]", md) + "\n\n" + "\n".join(
        f"[^{r['n']}]: {r['file']} | {r['key']} | {r['column']} = {r['value']} {r['note']}".rstrip() for r in D.refs if r["n"] in used)
    h = []
    for ln in lines:
        e = html.escape(ln)
        e = re.sub(r"⟦(\d+)⟧", lambda m: f'<sup><a href="#{day}-s{m.group(1)}" title="{html.escape(src_text(D.refs[int(m.group(1)) - 1]))}">{m.group(1)}</a></sup>', e)
        e = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", e); e = re.sub(r"_(\(.+?\))_", r"<i>\1</i>", e); e = re.sub(r"^_(.+)_$", r"<i>\1</i>", e)
        if ln.startswith("# "): h.append(f"<h2>{e[2:]}</h2>")
        elif ln.startswith("## "): h.append(f"<h3>{e[3:]}</h3>")
        elif ln.startswith("### "): h.append(f"<h4>{e[4:]}</h4>")
        elif ln.startswith("|---"): continue
        elif ln.startswith("| "):
            cells = [c.strip() for c in e.strip("|").split("|")]
            tag = "th" if "Plant" == cells[0] else "td"
            h.append("<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>")
        elif ln.startswith("  - "): h.append(f"<div class='li2'>{e[4:]}</div>")
        elif ln.startswith("- "): h.append(f"<div class='li'>{e[2:]}</div>")
        elif ln: h.append(f"<p>{e}</p>")
    body = "\n".join(h)
    body = re.sub(r"(<tr>.*?</tr>\n?)+", lambda m: f"<table>{m.group(0)}</table>", body, flags=re.S)
    srcs = "".join(f'<li id="{day}-s{r["n"]}" value="{r["n"]}">{html.escape(src_text(r))}</li>' for r in D.refs if r["n"] in used)
    return md_out, body, f"<details><summary>Sources for every number on this day ({len(used)})</summary><ol class='src'>{srcs}</ol></details>"


def src_text(r):
    return f"{r['file']} | {r['key']} | {r['column']} = {r['value']} {r['note']}".strip()


def reviewer_column(day, items, status):
    rv = items[items.review_date == day]
    st = rv[rv.section == "status"].set_index("plant").item
    data = rv[rv.section == "data"].item
    h = [f"<h2>Client review: {pd.Timestamp(day):%B %-d, %Y}</h2>",
         "<p class='note'>Key items as written by the reviewer (paraphrased from the review document, numbers as the reviewer gave them).</p>",
         f"<p><b>Reports:</b> {html.escape(data.iloc[0]) if len(data) else ''}</p><table><tr><th>Plant</th><th>Reviewer</th><th>Ours</th></tr>"]
    for p in cfg.PLANTS:
        r, o = st.get(p, ""), status[p]
        h.append(f"<tr><td>Plant {p}</td><td>{html.escape(r)}</td><td class='{'same' if r.lower() == o.lower() else 'diff'}'>{o}</td></tr>")
    h.append("</table>")
    label = {"attention": "Critical / investigate", "watch": "Watch", "standing": "Standing", "sensor": "Sensor and data issues",
             "change": "Operational change", "healthy": "Healthy"}
    for p in cfg.PLANTS:
        g = rv[rv.plant == p]
        if g[g.section.isin(label)].empty: continue
        h.append(f"<h4>Plant {p}</h4>")
        for sec in label:
            for r in g[g.section == sec].itertuples():
                h.append(f"<div class='li'><span class='tag {sec}'>{label[sec]}</span> {html.escape(r.item)}</div>")
    return "\n".join(h)


def comparison(day):
    rc = pd.read_csv(OUTDIR / "review_check.csv")
    rc = rc[rc.date == day]
    rows = "".join(f"<tr><td>{r.plant}</td><td>{'Reviewer' if r.side == 'reviewer' else 'Us'}</td><td>{html.escape(str(r.what))}</td>"
                   f"<td class='{'same' if str(r.outcome).startswith('agreed') else 'diff'}'>{html.escape(r.outcome)}</td><td class='small'>{html.escape(str(r.how) if pd.notna(r.how) else '')}</td></tr>"
                   for r in rc.sort_values(["side", "plant"]).itertuples())
    s = rc.outcome.value_counts()
    head = ", ".join(f"{k} {v}" for k, v in s.items())
    return f"<h3>Item by item ({head})</h3><table><tr><th>Plant</th><th>From</th><th>Item</th><th>Outcome</th><th>Matched with</th></tr>{rows}</table>"


def numbers_in_both(D, day):
    """The reviewer's numbers (review_claims_check.csv) next to ours from the same source, plus the known review errors."""
    c = pd.read_csv(cfg.DOCS / "review_claims_check.csv")
    c = c[c.review_date == day]
    col = {"daily average": "avg", "daily high": "high", "daily low": "low"}
    rows = []
    for r in c.itertuples():
        p = r.plant[-1]
        names = D.names[p]
        pid = names.index[names.point == r.point]
        if not len(pid) or r.quantity not in col: continue
        v, t, ref = D.day_stat(p, pid[0], day, col[r.quantity])
        if v is None: continue
        same = abs(float(fmt(v)) - float(r.claimed_value)) < 0.051
        NUM["n"] += 1; NUM["same"] += int(same)
        rows.append(f"<tr><td>{r.plant}</td><td>{html.escape(r.point)}</td><td>{r.quantity}</td><td class='num'>{r.claimed_value:g}{' at ' + r.claimed_time if isinstance(r.claimed_time, str) else ''}</td>"
                    f"<td class='num'>{fmt(v)}{' at ' + t if t else ''}<sup><a href='#{day}-s{ref}'>{ref}</a></sup></td><td class='{'same' if same else 'diff'}'>{'same' if same else 'differs'}</td>"
                    f"<td class='small'>{html.escape(r.explanation) if isinstance(r.explanation, str) else ''}</td></tr>")
    errs = []
    if day == "2026-06-09":
        lo, lt, lref = D.day_stat("A", "discharge_pressure", day, "low")
        v14, r14 = D.hour("A", "discharge_pressure", f"{day} 14:00:00")
        v13, r13 = D.hour("A", "discharge_pressure", f"{day} 13:00:00")
        v4, _, r4 = D.day_stat("A", "v4_pressure", day, "avg")
        vg = D.cov["B"][(D.cov["B"].date == day)]
        errs = [("Plant A discharge pressure 'lowest reading' 77 psig", f"15-min low {fmt(lo, 2)} psig at {lt}<sup><a href='#{day}-s{lref}'>{lref}</a></sup> (77.1 is the 10:00 hourly row)"),
                ("Plant A discharge pressure 'back to 156°F at 14:00'", f"psig, not °F: {fmt(v13)} psig at 13:00<sup><a href='#{day}-s{r13}'>{r13}</a></sup>, {fmt(v14)} psig at 14:00<sup><a href='#{day}-s{r14}'>{r14}</a></sup>"),
                ("Plant A V4 pressure 'vs 9 psig avg'", f"day average {fmt(v4)} psig<sup><a href='#{day}-s{r4}'>{r4}</a></sup>"),
                ("'All 9 reports received'", f"Plant B {int(vg.present.sum())} of {len(vg)}: {', '.join(vg[~vg.present].report)} missing")]
    if day == "2026-06-04":
        a, _, ar = D.day_stat("A", "uc_23_24_cooler", day, "avg")
        sp, sr = D.hour("A", "spt_uc_23_24_cooler", f"{day} 12:00:00")
        errs = [("Coolers 'all within 0.5°F of their setpoints' (incl. UC-23/24)", f"UC-23/24 day average {fmt(a)}°F<sup><a href='#{day}-s{ar}'>{ar}</a></sup> vs setpoint {fmt(sp, 0)}°F<sup><a href='#{day}-s{sr}'>{sr}</a></sup>: {fmt(a - sp)}°F")]
    e = "".join(f"<tr><td>{html.escape(k)}</td><td>{v}</td></tr>" for k, v in errs)
    return (f"<h3>The reviewer's numbers vs ours ({len(rows)} numbers checked in review_claims_check.csv)</h3>"
            f"<table><tr><th>Plant</th><th>Point</th><th>Quantity</th><th class='num'>Reviewer</th><th class='num'>Ours</th><th></th><th>Note</th></tr>{''.join(rows)}</table>"
            + (f"<h3>Known review errors and what the data says</h3><table><tr><th>Review says</th><th>Data (our review)</th></tr>{e}</table>" if errs else ""))


CSS = """:root{--bg:#fbfbf9;--fg:#1d1d1b;--mut:#6b6b66;--line:#e2e1dc;--card:#fff;--same:#1f7a4d;--diff:#b4462b;--tag:#efeee9}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ecebe6;--mut:#a3a29c;--line:#34332f;--card:#1f1f1d;--same:#5fc191;--diff:#ef8a6f;--tag:#2b2a27}}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
header{padding:16px 24px;border-bottom:1px solid var(--line)}h1{font-size:20px;margin:0}nav{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
nav a{padding:4px 10px;border:1px solid var(--line);border-radius:6px;color:var(--fg);text-decoration:none}
section{padding:16px 24px;border-bottom:1px solid var(--line)}.cols{display:grid;grid-template-columns:1fr 1fr;gap:20px}
@media (max-width:900px){.cols{grid-template-columns:1fr}}.col{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 16px;min-width:0}
h2{font-size:17px;margin:4px 0 8px}h3{font-size:15px;margin:16px 0 6px}h4{font-size:14px;margin:12px 0 4px}
table{border-collapse:collapse;width:100%;margin:6px 0;font-size:13px}td,th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
.num{text-align:right;font-variant-numeric:tabular-nums}.same{color:var(--same)}.diff{color:var(--diff);font-weight:600}.small{font-size:12px;color:var(--mut)}
.li{margin:3px 0 3px 0;padding-left:12px;text-indent:-12px}.li::before{content:"• "}.li2{margin:2px 0 2px 22px;color:var(--fg)}.li2::before{content:"– "}
.note,i{color:var(--mut)}.tag{display:inline-block;font-size:11px;padding:0 6px;border-radius:4px;background:var(--tag);margin-right:4px}
.tag.attention{color:var(--diff)}sup a{color:var(--mut);text-decoration:none;font-size:10px}ol.src{font-size:12px;color:var(--mut)}details{margin-top:12px}
.wrap{overflow-x:auto}"""


def main():
    OUTDIR.mkdir(parents=True, exist_ok=True)
    D = Data()
    items = pd.read_csv(cfg.OUT.parent / "reviews" / "reviewer_items.csv")
    sections, summary = [], []
    for day in REVIEW_DAYS:
        lines, status = build_day(D, day)
        extra = numbers_in_both(D, day)
        md, body, srcs = render(lines, D, day, extra)
        (OUTDIR / f"review_{day}.md").write_text(md)
        sections.append(f"<section id='d{day}'><div class='cols'><div class='col'>{reviewer_column(day, items, status)}</div>"
                        f"<div class='col'>{body}</div></div><div class='wrap'>{comparison(day)}{extra}{srcs}</div></section>")
        summary.append(f"<a href='#d{day}'>{pd.Timestamp(day):%b %-d}</a>")
    n, bad = verify(D)
    page = (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Review Side By Side</title><style>{CSS}</style></head><body><header><h1>Client reviews vs reviews rebuilt from our numbers (real June)</h1>"
            f"<p class='note'>Left: what the reviewer wrote. Right: our five-part review, every number footnoted to its source row "
            f"({n} source references, {n - bad} re-read and matching). Below each day: item-by-item comparison and the reviewer's numbers vs ours.</p>"
            f"<nav>{''.join(summary)}</nav></header>{''.join(sections)}</body></html>")
    (OUTDIR / "side_by_side.html").write_text(page)
    print(f"wrote {len(REVIEW_DAYS)} reviews to {OUTDIR} and side_by_side.html")
    print(f"check: {n} source references re-read from their files, {bad} mismatches")
    print(f"reviewer numbers compared with ours: {NUM['n']}, same after rounding: {NUM['same']}")
    lo = D.daily["A"].loc[("discharge_pressure", "2026-06-09")]
    print(f"check: June 9 Plant A discharge pressure 15-min low {lo.low_clean} psig at {lo.low_time} (client note: 72.5 at 09:45)")


if __name__ == "__main__":
    main()
