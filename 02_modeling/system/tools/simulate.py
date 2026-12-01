"""Phase 2: simulated test bench. Generates extra days after the real history and injects labelled faults.

  python tools/simulate.py --run open1 --seed 7            open run: labels in outputs/sim/open1/labels.csv
  python tools/simulate.py --run blind1 --blind            blind run: a random seed; labels (and the seed) go ONLY to
                                                           ~/cci_blind_labels/blind1_labels.csv (or --labels-dir)
  --compressor-faults                                      also inject the Plant B compressor slow faults (Phase 3),
                                                           drawn after every other fault, so the other faults of a
                                                           seed stay exactly where they were
The data folder (outputs/sim/<run>/data) is a complete cleaned-format dataset (real April-September history + the
simulated days), so the frozen v3 detection code runs on it unchanged (tools/run_sim.py). No model reads the labels.

How a normal simulated day is made (one per plant per day, all sensors together):
  value = learned normal (sensor x hour x day type) + weather term + noise, where
    learned normal + noise = a real April 1 - May 19 day of the same day type (a "donor" day; before the Back Dock
                             fault E21; days with a missing report are not used). Taking all sensors from the same
                             donor keeps lead/lag, defrosts, production cycles and cross-sensor patterns realistic.
    weather term           = the sensor's learned weather slope (step1_weather_sensitivity.csv, |corr| >= 0.3) times
                             (outdoor temperature of another donor day - the donor's own outdoor temperature); none
                             for compressor readings (their slope is the lead/lag duty, not a weather effect);
                             the other day's weather is also written to the weather file, so the models see it.
    extra noise            = AR(1) (phi 0.7), 0.2 x the sensor's normal spread (not for compressors, setpoints,
                             counters or production-cycled equipment), so repeated donors are never identical.
  15-minute data: straight lines between the hourly values plus small noise sized from the real gap between the
  15-minute and hourly highs/lows, and the donor's own 15-minute high and low put back at their times (this keeps
  the 02:45 QFM spike and short pressure dips). Hourly rows are the :00 values; the daily summary comes from the
  15-minute data. Operations records for the day (schedule, receipts, dock doors, detector readings) are the
  donor day's, moved to the new date. Then the cleaning flags are applied by tools/cleaning_rules.py, which copies
  00_data_cleaning/build.py exactly, plus the Phase 5 intake's general zero-fill check (intake.py; bench v3). With
  --build-py-only the check is left out, as in bench v1 and v2, where a new zero-filled export was not flagged.

Faults (sizes small / medium / large; shapes based on real events):
  should alert  receiver_empty (Plant A HPR to 0% for 1 / 2 / 4 h with the June 9 deviations of the other sensors),
                compressor_trip (Plant B, all running compressors off for 30 / 75 / 180 min, rooms warm meanwhile),
                peak_rising (the 02:45 QFM spike or Plant C Preweigh 03:00 spike growing 0.5 / 1 / 2 F a day, 14 days),
                receiver_slow_drop (Plant A HPR falling 0.1 / 0.2 / 0.4 % a day for 21 days),
                ammonia_growing (small detections at one detector becoming more frequent over 28 days),
                ammonia_loss (ammonia_growing at Plant A during a receiver drop: the E10 story),
                ammonia_reading (one reading of 30 / 160 / 320 ppm),
                food_safety (a cooler above 41F for 1 / 2 / 4 h)
  must not alert broken sensors (stuck, dead -459.67, impossible 180-280F jumps; 6 / 24 / 72 h),
                washdown warm-up (+2 / +4 / +6F in washdown rooms during a sanitation window),
                delivery warm-up (+3 / +6 / +10F on a freezer or cooler for 90 min after a temperature-controlled
                receipt), missing report (one report not exported), zero-filled hours (a plant's export reads 0.0
                from 14:00, like E08)
  with --compressor-faults (Phase 3; one per size; 28 days on a running C-01, C-02 or C-03, then back to normal;
  changed only in hours the machine runs, so lag weeks, trips and zero-filled hours stay as they are):
                compressor_wear (motor load +0.05 / 0.1 / 0.2 % FLA a day at the same slide valve: E18 shape),
                oil_filter (oil filter differential +0.03 / 0.06 / 0.12 psid a day, oil pump pressure 0.4 psi lower per
                psid: the C-02 July-September pattern), oil_hot (oil separator +1 / 2 / 3F from the start: E16 shape)
"""
import argparse
import json
import secrets
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
SYS = HERE.parent
sys.path.insert(0, str(SYS)); sys.path.insert(0, str(HERE))
import config as cfg                                   # noqa: E402
from detect import COLD, CYCLED, WASHDOWN, role        # noqa: E402  (read only: which sensors are which)
from cleaning_rules import flag_day_rows, summary_flags  # noqa: E402
from intake import never_zero_points, zero_fill_mask    # noqa: E402  (the Phase 5 intake's general zero-fill check)

DONOR = ("2026-04-01", "2026-05-19")
SIM_START = pd.Timestamp("2026-10-01")
NOISE_FRAC, NOISE_PHI = 0.2, 0.7
SIM_FILE = "Plant{p}_{d}_bench.txt"
OPS_FILES = {"schedule": "production_and_sanitation_schedule_2026-04_to_09.csv", "receiving": "receiving_log_2026-04_to_09.csv",
             "dock": "dock_door_events_2026-04_to_09.csv", "weather": "weather_service_hourly_2026-04_to_09.csv",
             "ammonia": "ammonia_detector_events_2026-04_to_09.csv"}
DETECTORS = pd.read_csv(cfg.OPS / "ammonia_detector_calibration_status_2026-09-30.csv")


def pick(rng, seq):
    """One item of seq as a plain Python value (numpy's choice returns numpy strings)."""
    seq = list(seq)
    return seq[int(rng.integers(len(seq)))]


def shift_ts(s, days):
    t = pd.to_datetime(s, errors="coerce")
    return (t + pd.Timedelta(days=days)).dt.strftime("%Y-%m-%d %H:%M").where(t.notna(), s)


class Plant:
    """Everything needed to make normal days for one plant."""
    def __init__(self, p, rng, wx):
        self.p, self.rng = p, rng
        d = cfg.CONTROLLER / f"Plant {p}"
        self.h = pd.read_csv(d / f"Plant{p}_hourly_long.csv", low_memory=False)
        self.s = pd.read_csv(d / f"Plant{p}_daily_summary.csv", low_memory=False)
        self.cov = pd.read_csv(d / f"Plant{p}_coverage.csv")
        self.inv = pd.read_csv(d / f"Plant{p}_point_inventory.csv")
        bad = set(self.cov[~self.cov.present].date)
        days = sorted(x for x in self.h.date.unique() if DONOR[0] <= x <= DONOR[1] and x not in bad)
        self.donors = {"weekday": [x for x in days if pd.Timestamp(x).dayofweek < 5], "weekend": [x for x in days if pd.Timestamp(x).dayofweek >= 5]}
        self.all_donors = days
        hd = self.h[self.h.date.isin(days)]
        meas = hd[~hd.is_setpoint].drop_duplicates(["date", "point_id", "hour"])
        self.points = sorted(meas.point_id.unique())
        self.unit = meas.drop_duplicates("point_id").set_index("point_id").unit
        self.raw = {dt: g.pivot(index="point_id", columns="hour", values="value_raw").reindex(self.points) for dt, g in meas.groupby("date")}
        sd = self.s[self.s.date.isin(days) & ~self.s.is_setpoint].drop_duplicates(["date", "point_id"])
        self.sum = {dt: g.set_index("point_id").reindex(self.points) for dt, g in sd.groupby("date")}
        self.rows = {dt: g.sort_values(["report", "point_id", "hour"]).reset_index(drop=True) for dt, g in self.h[self.h.date.isin(days)].groupby("date")}
        self.srows = {dt: g.reset_index(drop=True) for dt, g in self.s[self.s.date.isin(days)].groupby("date")}
        self.covrows = {dt: g.reset_index(drop=True) for dt, g in self.cov[self.cov.date.isin(days)].groupby("date")}
        # Weather slope (learned, step1_weather_sensitivity.csv) and outdoor temperature per day.
        ws = pd.read_csv(cfg.OUT / "step1_weather_sensitivity.csv")
        ws = ws[(ws.plant_code == p) & ws.keep].set_index("point_id").slope
        self.beta = np.array([ws.get(x, 0.0) for x in self.points])
        self.temps = {dt: g.set_index(g.timestamp_local.str[11:13].astype(int)).temp_F.reindex(range(24)).interpolate().bfill().ffill().to_numpy()
                      for dt, g in wx[wx.plant == f"Plant {p}"].assign(date=lambda x: x.timestamp_local.str[:10]).groupby("date")}
        # Noise sizes: AR(1) extra noise from the normal spread; 15-minute noise from the 15-min vs hourly gap.
        R = np.stack([self.raw[dt].to_numpy(float) for dt in days])            # days x points x 24
        mad = np.nanmedian(np.abs(R - np.nanmedian(R, axis=0)), axis=0)        # points x 24
        spread = 1.4826 * np.nanmedian(mad, axis=1)
        roles = [role(p, x, self.unit[x]) for x in self.points]
        no_noise = np.array([r == "compressor" or (p, x) in CYCLED or self.unit[x] not in cfg.MODELED_UNITS
                             for x, r in zip(self.points, roles)])
        self.sig_eta = np.where(no_noise, 0.0, NOISE_FRAC * np.nan_to_num(spread))
        # No weather term on compressor readings either (Phase 3 bench fix): their April-May "weather slope" is the
        # lead/lag duty, not physics (C-02 load 3.7% FLA per F), and it made idle machines read -62 to +148% FLA.
        self.beta = np.where([r == "compressor" for r in roles], 0.0, self.beta)
        hi = np.stack([self.sum[dt].high_raw.to_numpy(float) for dt in days]); lo = np.stack([self.sum[dt].low_raw.to_numpy(float) for dt in days])
        gap = np.nanmedian(np.maximum(hi - np.nanmax(R, axis=2), np.nanmin(R, axis=2) - lo), axis=0)
        self.sig15 = np.where(no_noise, 0.0, np.clip(np.nan_to_num(gap) / 2, 0, 3))
        self.roles = dict(zip(self.points, roles))
        self.idx = {x: i for i, x in enumerate(self.points)}

    def running(self, values):
        return frozenset(x for x in self.points if x.startswith("motor_load_c0") and values[self.idx[x]] > 5)

    def day(self, D, prev=None):
        """A normal simulated day: (donor date, weather date, 15-minute array points x 96). At Plant B the donor is
        chosen so the compressors running at 00:00 are the ones that ran at 23:00 the day before (no artificial
        switch-off at midnight)."""
        dt = "weekend" if D.dayofweek >= 5 else "weekday"
        cands = self.donors[dt]
        if True:
            # Every plant follows runs of consecutive real days (same weekday), so day-to-day persistence (a chronic
            # warm room, a slow weekly pattern) and midnight compressor hand-overs are real ones. When a run ends (end of
            # the donor window, or 10% of days at random) it jumps; at Plant B to a donor with the same compressors
            # running at 00:00 as at 23:00 the day before.
            same_dow = [d for d in self.all_donors if pd.Timestamp(d).dayofweek == D.dayofweek]
            nxt = (pd.Timestamp(self.last) + pd.Timedelta(days=1)).strftime("%Y-%m-%d") if getattr(self, "last", None) else None
            if nxt in same_dow and self.rng.random() < 0.9:
                cands = [nxt]
            elif prev is not None and self.p == "B":
                want = self.running(prev[:, 92])
                state = lambda d: self.running(self.raw[d].to_numpy(float)[:, 0])
                cands = [d for d in same_dow if state(d) == want] or \
                        sorted(same_dow, key=lambda d: len(want ^ state(d)))[:max(1, len(same_dow) // 3)]
            else:
                cands = same_dow
        donor = pick(self.rng, cands); wday = pick(self.rng, self.all_donors)
        self.last = donor
        Vd = self.raw[donor].to_numpy(float)
        sent = np.isclose(Vd, 459.6)
        Td, Tw = self.temps.get(donor, np.zeros(24)), self.temps.get(wday, np.zeros(24))
        V = Vd + self.beta[:, None] * (Tw - Td)[None, :]
        eta = np.zeros_like(V)
        e = self.rng.normal(0, 1, V.shape) * np.sqrt(1 - NOISE_PHI ** 2)
        for h in range(24):
            eta[:, h] = (NOISE_PHI * eta[:, h - 1] if h else 0) + e[:, h]
        V = V + eta * self.sig_eta[:, None]
        V[sent] = 459.6
        Q = np.repeat(V, 4, axis=1)
        nxt = np.concatenate([V[:, 1:], V[:, -1:]], axis=1)
        frac = np.tile(np.arange(4) / 4, 24)
        Q = Q + (np.repeat(nxt, 4, axis=1) - Q) * frac
        noise = self.rng.normal(0, 1, Q.shape) * self.sig15[:, None]
        noise[:, ::4] = 0
        Q = Q + noise
        # Put the donor's own 15-minute high and low back (shifted by today's change at that hour).
        sm = self.sum[donor]
        for col, tcol, fn in [("high_raw", "high_time", np.maximum), ("low_raw", "low_time", np.minimum)]:
            for i, (v, t) in enumerate(zip(sm[col].to_numpy(float), sm[tcol])):
                if not isinstance(t, str) or np.isnan(v) or abs(v) > 400 or sent[i].any(): continue
                hh, mm = int(t[:2]), int(t[3:5]); slot = hh * 4 + mm // 15
                if slot % 4 == 0: continue
                Q[i, slot] = fn(Q[i, slot], v + (V[i, hh] - Vd[i, hh]))
        Q[np.repeat(sent, 4, axis=1)] = -459.67
        return donor, wday, np.round(Q, 2)


def jun9_signature():
    """Deviation from normal of every Plant A sensor in the hours of the real June 9 receiver event (09:00-14:00)."""
    m = pd.read_pickle(cfg.OUT / "expected_final.pkl")
    j = m[(m.plant_code == "A") & (m.date == "2026-06-09") & m.hour.between(9, 14) & m.usable & m.exp_med.notna()]
    j = j[j.point_id.ne("hpr_v1_level") & ~j.point_id.isin(["ambient_temperature", "hvac_1"])]
    big = j.groupby("point_id").z.apply(lambda z: z.abs().max() > 3.5)
    j = j[j.point_id.isin(big[big].index)]
    return {pid: dict(zip(g.hour - 9, g.value_clean - g.exp_med)) for pid, g in j.groupby("point_id")}


class Bench:
    def __init__(self, seed, burn_in, test_days, blind, compressor_faults=False, build_py_only=False):
        self.seed, self.blind, self.compressor_faults, self.build_py_only = seed, blind, compressor_faults, build_py_only
        self.never_zero = never_zero_points()
        self.rng = np.random.default_rng(seed)
        self.days = list(pd.date_range(SIM_START, periods=burn_in + test_days, freq="D"))
        self.test = self.days[burn_in:]
        wx = pd.read_csv(cfg.OPS / OPS_FILES["weather"])
        self.plants = {p: Plant(p, self.rng, wx) for p in cfg.PLANTS}
        self.Q, self.donor, self.wday, self.hourly_override = {}, {}, {}, {}
        for D in self.days:
            for p, P in self.plants.items():
                self.donor[(p, D)], self.wday[(p, D)], self.Q[(p, D)] = P.day(D, self.Q.get((p, D - pd.Timedelta(days=1))))
        self.ops = self.copy_ops(wx)
        self.labels, self.busy, self.missing, self.slow = [], set(), set(), []

    # ---------- operations records of the donor days, moved to the new dates ----------
    def copy_ops(self, wx):
        src = {k: pd.read_csv(cfg.OPS / f) for k, f in OPS_FILES.items() if k != "weather"}
        out = {k: [] for k in OPS_FILES}
        n = 0
        for (p, D), donor in self.donor.items():
            shift = (D - pd.Timestamp(donor)).days
            pl = f"Plant {p}"
            s = src["schedule"]; s = s[(s.plant == pl) & (s.date == donor)].copy()
            s["date"] = D.strftime("%Y-%m-%d"); s["start_ts"] = shift_ts(s.start_ts, shift); s["end_ts"] = shift_ts(s.end_ts, shift)
            out["schedule"].append(s)
            r = src["receiving"]; r = r[(r.plant == pl) & (r.date == donor)].copy()
            ids = {}
            for i in r.index:
                n += 1; ids[r.at[i, "receipt_id"]] = f"S{n:06d}"
            r["receipt_id"] = r.receipt_id.map(ids); r["date"] = D.strftime("%Y-%m-%d")
            for c in ["appointment", "arrived_at_door"]: r[c] = shift_ts(r[c], shift)
            out["receiving"].append(r)
            k = src["dock"]; k = k[(k.plant == pl) & (k.date == donor)].copy()
            k["event_id"] = [f"{p}-SIM{n}-{i}" for i in range(len(k))]; k["receipt_id"] = k.receipt_id.map(ids)
            k["date"] = D.strftime("%Y-%m-%d")
            for c in ["opened", "closed", "closed_raw"]: k[c] = shift_ts(k[c], shift)
            out["dock"].append(k)
            a = src["ammonia"]; a = a[(a.plant == pl) & (a.timestamp.str[:10] == donor)].copy()
            a["timestamp"] = shift_ts(a.timestamp, shift)
            out["ammonia"].append(a)
            w = wx[(wx.plant == pl) & (wx.timestamp_local.str[:10] == self.wday[(p, D)])].copy()
            w["timestamp_local"] = shift_ts(w.timestamp_local, (D - pd.Timestamp(self.wday[(p, D)])).days)
            out["weather"].append(w)
        return {k: pd.concat(v, ignore_index=True) for k, v in out.items()}

    # ---------- scheduling helpers ----------
    def conflicts(self, p, pts, t0, t1):
        """True if a slow fault at plant p uses one of pts (or pts is plant-wide) and overlaps [t0 - 1 day, t1 + 1 day]."""
        for (sp, spts, s0, s1) in self.slow:
            if sp == p and ("*" in pts or set(pts) & spts) and t0 - pd.Timedelta(days=1) <= s1 and t1 + pd.Timedelta(days=1) >= s0:
                return True
        return False

    def free_day(self, p, weekday=None, pad=1, pts=(), days=1):
        for _ in range(2000):
            D = self.test[self.rng.integers(0, len(self.test) - days + 1)]
            if weekday is not None and (D.dayofweek < 5) != weekday: continue
            if any((p, D + pd.Timedelta(days=k)) in self.busy for k in range(-pad, pad + days)): continue
            if pts and self.conflicts(p, pts, D, D + pd.Timedelta(days=days)): continue
            for k in range(days): self.busy.add((p, D + pd.Timedelta(days=k)))
            return D
        raise RuntimeError("no free day")

    def label(self, **k):
        k.setdefault("fault_id", f"F{len(self.labels) + 1:03d}")
        if k.get("timescale") == "days" and k.get("should_alert"):      # remember slow faults (sensors and window + 3 days)
            self.slow.append((k["plant"], set(k["points"]), pd.Timestamp(k["start"]), pd.Timestamp(k["end"]) + pd.Timedelta(days=3)))
        k["start"], k["end"] = pd.Timestamp(k["start"]).strftime("%Y-%m-%d %H:%M"), pd.Timestamp(k["end"]).strftime("%Y-%m-%d %H:%M")
        k["points"] = ";".join(k["points"]); k["match_rules"] = ";".join(k["match_rules"])
        self.labels.append(k)

    def series(self, p, pid, t0, t1):
        """Yield (day, array, slot slice) pieces of one sensor's 15-minute series between t0 and t1."""
        i = self.plants[p].idx[pid]
        t = t0
        while t < t1:
            D = t.normalize(); end = min(t1, D + pd.Timedelta(days=1))
            if (p, D) in self.Q:   # from the first 15-minute slot at or after t up to (not including) the slot at the end
                a, b = int(np.ceil((t - D).total_seconds() / 900)), int(np.ceil((end - D).total_seconds() / 900))
                yield D, self.Q[(p, D)][i], slice(a, b)
            t = end

    def add(self, p, pid, t0, t1, fn):
        """Apply fn(values, minutes_since_t0) to the 15-minute values of pid in [t0, t1)."""
        for D, arr, sl in self.series(p, pid, t0, t1):
            mins = (D + pd.to_timedelta(np.arange(sl.start, sl.stop) * 15, unit="m") - t0).total_seconds() / 60
            arr[sl] = fn(arr[sl], mins)

    # ---------- faults that should alert ----------
    def receiver_empty(self, sig):
        for size, hours in [("small", 1), ("medium", 2), ("large", 4)]:
            for _ in range(self.n_per_size()):
                D = self.free_day("A", weekday=True, pts=["hpr_v1_level"] + list(sig))
                t0 = D + pd.Timedelta(hours=int(self.rng.integers(8, 14)))
                t1 = t0 + pd.Timedelta(hours=hours)
                self.add("A", "hpr_v1_level", t0, t1, lambda v, m: v * 0)
                for pid, prof in sig.items():          # June 9 deviations in the event hours, then fading over 2 hours
                    last = prof.get(min(hours - 1, 4), 0)
                    steps = [prof.get(min(k, 4), 0) for k in range(hours)] + [0.5 * last, 0.25 * last]
                    for k, dv in enumerate(steps):
                        if pid in self.plants["A"].idx and not np.isnan(dv):
                            self.add("A", pid, t0 + pd.Timedelta(hours=k), t0 + pd.Timedelta(hours=k + 1), lambda v, m, dv=dv: v + dv)
                self.label(type="receiver_empty", size=size, size_value=f"{hours} h", plant="A", points=["hpr_v1_level"] + list(sig),
                           start=t0, end=t1, should_alert=True, timescale="hours",
                           match_rules=["receiver", "sudden", "plant_event", "food_safety", "comp_trip", "A7_trip_with_ammonia"],
                           note="copy of the June 9 receiver event (other sensors move by their June 9 deviations)")

    def compressor_trip(self):
        P = self.plants["B"]
        for size, mins in [("small", 30), ("medium", 75), ("large", 180)]:
            for _ in range(self.n_per_size()):
                D = self.free_day("B", weekday=True, pts=["*"])
                t0 = D + pd.Timedelta(hours=int(self.rng.integers(8, 20)), minutes=int(self.rng.integers(5, 50)))
                t1 = t0 + pd.Timedelta(minutes=mins)
                running = [x for x in P.points if x.startswith("motor_load_c0") and self.Q[("B", D)][P.idx[x]][int((t0 - D).total_seconds() // 900)] > 20]
                for ml in running:
                    c = ml[-3:]
                    for pid in [ml, f"slide_valve_{c}"]:
                        if pid in P.idx: self.add("B", pid, t0, t1, lambda v, m: v * 0)
                warm = [x for x in P.points if P.roles[x] in ("cold_room", "freezer") and ("B", x) not in CYCLED]
                for pid in warm:   # rooms warm while nothing cools, then recover over 2 hours
                    self.add("B", pid, t0, t1 + pd.Timedelta(hours=2),
                             lambda v, m, L=mins: v + np.where(m < L, 1.5 * m / 60, 1.5 * L / 60 * np.clip(1 - (m - L) / 120, 0, 1)))
                self.label(type="compressor_trip", size=size, size_value=f"{mins} min", plant="B", points=["compressors"] + running + warm,
                           start=t0, end=t1, should_alert=True, timescale="hours",
                           match_rules=["comp_trip", "A7_trip_with_ammonia", "plant_event", "sudden", "food_safety"],
                           note=f"running compressors {', '.join(running)} at 0% load; backup back after {mins} min")

    def peak_rising(self):
        targets = [("A", ["uf_3_qfm", "uf_4_qfm"], 2, 45), ("C", ["preweigh_room_temp"], 3, 0)]
        sizes = [("small", 0.5), ("medium", 1.0), ("large", 2.0)]
        self.rng.shuffle(sizes)
        plan = [(targets[0], sizes[0], 0), (targets[1], sizes[1], 0), (targets[0], sizes[2], 1)]
        for (p, pids, hh, mm), (size, rate), k in plan:
            start = self.test[int(self.rng.integers(0, 10)) + k * 42]
            for day_i in range(14):
                D = start + pd.Timedelta(days=day_i)
                t = D + pd.Timedelta(hours=hh, minutes=mm)
                for pid in pids:      # the recurring spike, plus its 15 minutes either side at 60%
                    self.add(p, pid, t, t + pd.Timedelta(minutes=15), lambda v, m, r=rate * (day_i + 1): v + r)
                    for dt_ in (-15, 15):
                        self.add(p, pid, t + pd.Timedelta(minutes=dt_), t + pd.Timedelta(minutes=dt_ + 15), lambda v, m, r=rate * (day_i + 1): v + 0.6 * r)
            self.label(type="peak_rising", size=size, size_value=f"{rate} F/day", plant=p, points=pids, start=start,
                       end=start + pd.Timedelta(days=13, hours=23), should_alert=True, timescale="days",
                       match_rules=["peak_rising", "peak_trend", "drift"], note=f"recurring {hh:02d}:{mm:02d} spike grows {rate}F a day for 14 days (E03 shape)")

    def receiver_slow_drop(self):
        sizes = [("small", 0.1), ("medium", 0.2), ("large", 0.4)]
        self.rng.shuffle(sizes)
        start = self.test[int(self.rng.integers(0, 5))]
        windows = []
        for size, rate in sizes:
            t1 = start + pd.Timedelta(days=21); back = t1 + pd.Timedelta(days=7)
            self.add("A", "hpr_v1_level", start, back,
                     lambda v, m, r=rate: v - np.where(m < 21 * 1440, r * m / 1440, r * 21 * np.clip(1 - (m - 21 * 1440) / (7 * 1440), 0, 1)))
            self.label(type="receiver_slow_drop", size=size, size_value=f"{rate} %/day", plant="A", points=["hpr_v1_level"], start=start,
                       end=t1, should_alert=True, timescale="days", match_rules=["drift", "A5_possible_loss"],
                       note=f"HPR level falls {rate}% a day for 21 days, then recovers over 7 days (E10 shape)")
            windows.append((size, start, t1))
            start = back + pd.Timedelta(days=7)          # a week between drops, so one drop's alerts do not spill into the next
        return windows

    def ammonia_growing(self, receiver_windows):
        # Plant A: during one receiver drop (the E10 story); Plants B and C: on their own.
        sizes = [("small", (1, 3)), ("medium", (1, 7)), ("large", (2, 7))]
        self.rng.shuffle(sizes)
        win = receiver_windows[int(self.rng.integers(0, len(receiver_windows)))]
        rows = []
        for (size, (r0, r1)), p in zip(sizes, ["A", "B", "C"]):
            det = pick(self.rng, DETECTORS[DETECTORS.plant == f"Plant {p}"].detector_id.to_numpy())
            loc = DETECTORS.set_index("detector_id").location[det]
            start = (win[1] + pd.Timedelta(days=2)) if p == "A" else self.test[int(self.rng.integers(0, len(self.test) - 35))]
            n = 0
            for wk in range(4):                       # detections per week rise from r0 to r1 (r1=7: daily)
                per_week = int(round(r0 + (r1 - r0) * wk / 3))
                for dday in sorted(self.rng.choice(7, size=min(per_week, 7), replace=False)):
                    t = start + pd.Timedelta(days=wk * 7 + int(dday), hours=int(self.rng.integers(0, 24)), minutes=int(self.rng.integers(0, 60)))
                    ppm = round(float(self.rng.uniform(4, 9) + 6 * wk / 3), 1)
                    rows.append({"timestamp": t.strftime("%Y-%m-%d %H:%M"), "plant": f"Plant {p}", "detector_id": det, "location": loc,
                                 "location_logged": loc, "duration_min": int(self.rng.integers(5, 25)), "peak_ppm": ppm, "level": "Below alarm (logged)"})
                    n += 1
            end = start + pd.Timedelta(days=27, hours=23)
            self.label(type="ammonia_growing", size=size, size_value=f"{r0}->{r1} per week", plant=p, points=[det], start=start, end=end,
                       should_alert=True, timescale="days", match_rules=["A4_growing_leak", "A5_possible_loss"],
                       note=f"{n} small detections (4-15 ppm) at {det}, more each week")
            if p == "A":
                self.label(type="ammonia_loss", size=win[0], size_value=f"receiver drop {win[0]} + growing detections", plant="A",
                           points=[det, "hpr_v1_level"], start=start, end=min(end, win[2] + pd.Timedelta(days=3)), should_alert=True,
                           timescale="days", match_rules=["A5_possible_loss"], note="detections growing while the receiver level falls (E10)")
        self.ops["ammonia"] = pd.concat([self.ops["ammonia"], pd.DataFrame(rows)], ignore_index=True)

    def ammonia_reading(self):
        rows = []
        for size, ppm, rule in [("small", 30, "A3_warning"), ("medium", 160, "A2_alarm"), ("large", 320, "A1_idlh")]:
            for _ in range(self.n_per_size()):
                p = pick(self.rng, cfg.PLANTS)
                det = pick(self.rng, DETECTORS[DETECTORS.plant == f"Plant {p}"].detector_id.to_numpy())
                D = self.free_day(p, pts=[det])
                t = D + pd.Timedelta(hours=int(self.rng.integers(0, 24)), minutes=int(self.rng.integers(0, 60)))
                dur = int(self.rng.integers(10, 40))
                rows.append({"timestamp": t.strftime("%Y-%m-%d %H:%M"), "plant": f"Plant {p}", "detector_id": det,
                             "location": DETECTORS.set_index("detector_id").location[det], "location_logged": "various",
                             "duration_min": dur, "peak_ppm": float(ppm), "level": "Below alarm (logged)"})
                self.label(type="ammonia_reading", size=size, size_value=f"{ppm} ppm", plant=p, points=[det], start=t,
                           end=t + pd.Timedelta(minutes=dur), should_alert=True, timescale="hours", match_rules=[rule, "A1_idlh", "A2_alarm", "A3_warning", "A7_trip_with_ammonia"],
                           note=f"one detector reading of {ppm} ppm (expected rule {rule})")
        self.ops["ammonia"] = pd.concat([self.ops["ammonia"], pd.DataFrame(rows)], ignore_index=True)

    def food_safety(self):
        for size, hours in [("small", 1), ("medium", 2), ("large", 4)]:
            for _ in range(self.n_per_size()):
                p = pick(self.rng, cfg.PLANTS)
                P = self.plants[p]
                rooms = [x for x in COLD[p] if x in P.idx and np.nanmedian(P.raw[P.all_donors[0]].loc[x]) < 38.5]
                pid = pick(self.rng, rooms)
                D = self.free_day(p, pts=[pid])
                t0 = D + pd.Timedelta(hours=int(self.rng.integers(1, 20)), minutes=pick(self.rng, [0, 15, 30, 45]))
                top = float(self.rng.uniform(43.5, 46.5))
                ramp = 15                                  # 15 minutes up, hold, 15 minutes down: about `hours` above 41F
                total = hours * 60 + ramp
                self.add(p, pid, t0, t0 + pd.Timedelta(minutes=total),
                         lambda v, m: np.maximum(v, np.where(m < ramp, v + (top - v) * m / ramp, np.where(m < total - ramp, top, top - (top - v) * (m - total + ramp) / ramp))))
                # The label window is measured from the injected data: first to last 15-minute value above 41F.
                above = [D + pd.Timedelta(minutes=15 * i) for D_, arr, sl in self.series(p, pid, t0, t0 + pd.Timedelta(minutes=total))
                         for i in range(sl.start, sl.stop) if arr[i] > 41 for D in [D_]]
                hrs_above = (len(above)) * 15 / 60
                self.label(type="food_safety", size=size, size_value=f"{hours} h above 41F", plant=p, points=[pid],
                           start=above[0], end=above[-1] + pd.Timedelta(minutes=15), should_alert=True, timescale="hours",
                           match_rules=["food_safety", "plant_event", "sudden"],
                           note=f"{pid} held at {top:.1f}F; {hrs_above:g} h of 15-minute values above 41F; "
                                f"{sum(1 for t in above if t.minute == 0)} hourly rows above 41F")

    # ---------- faults that must NOT alert ----------
    def broken_sensors(self):
        for kind in ["stuck", "dead", "jump"]:
            for size, hours in [("small", 6), ("medium", 24), ("large", 72)]:
                p = pick(self.rng, cfg.PLANTS)
                P = self.plants[p]
                # Room temperatures only: the cleaning rules treat engine-room, ambient and HVAC points differently.
                cands = [x for x in P.points if P.unit[x] == "degF" and P.roles[x] in ("cold_room", "freezer", "room_other") and (p, x) not in CYCLED]
                for _ in range(50):
                    pid = pick(self.rng, cands)
                    if not any(sp == p and pid in spts for sp, spts, _, _ in self.slow): break
                D = self.free_day(p, pts=[pid], days=3 if hours == 72 else 1)
                t0 = D + (pd.Timedelta(hours=int(self.rng.integers(6, 16))) if hours == 6 else pd.Timedelta(0))
                t1 = t0 + pd.Timedelta(hours=hours)
                if kind == "stuck":
                    v0 = self.Q[(p, D)][P.idx[pid]][int((t0 - D).total_seconds() // 900)]
                    self.add(p, pid, t0, t1, lambda v, m, v0=v0: v * 0 + v0)
                elif kind == "dead":
                    self.add(p, pid, t0, t1, lambda v, m: v * 0 - 459.67)
                else:
                    self.add(p, pid, t0, t1, lambda v, m: self.rng.uniform(180, 280, len(v)))
                self.label(type=f"sensor_{kind}", size=size, size_value=f"{hours} h", plant=p, points=[pid], start=t0, end=t1,
                           should_alert=False, timescale="hours", match_rules=[], note={"stuck": "reading frozen at one value",
                           "dead": "dead sensor (-459.67; hourly export 459.6)", "jump": "impossible 180-280F readings"}[kind])

    def washdown(self):
        s = self.ops["schedule"]
        for size, dT in [("small", 2), ("medium", 4), ("large", 6)]:
            for _ in range(500):
                p = pick(self.rng, ["A", "C"])
                win = s[(s.plant == f"Plant {p}") & (s.activity == "Sanitation") & (pd.to_datetime(s.date) >= self.test[0])]
                r = win.iloc[int(self.rng.integers(0, len(win)))]
                D = pd.Timestamp(r.date)
                if any((p, D + pd.Timedelta(days=k)) in self.busy for k in (-1, 0, 1)): continue
                if self.conflicts(p, WASHDOWN[p], D, D): continue
                self.busy.add((p, D)); break
            t0, t1 = pd.Timestamp(r.start_ts), pd.Timestamp(r.end_ts)
            rooms = [x for x in WASHDOWN[p] if x in self.plants[p].idx]
            L = (t1 - t0).total_seconds() / 60
            for pid in rooms:
                self.add(p, pid, t0, t1, lambda v, m, d=dT: v + d * np.minimum(1, np.minimum(m, L - m) / 45))
            self.label(type="washdown_warmup", size=size, size_value=f"+{dT}F", plant=p, points=rooms, start=t0, end=t1, should_alert=False,
                       timescale="hours", match_rules=[], note="washdown rooms warm during a scheduled sanitation window")

    def delivery(self):
        rc = self.ops["receiving"]
        for size, dT in [("small", 3), ("medium", 6), ("large", 10)]:
            for _ in range(500):
                r = rc[(rc.temp_applicable.astype(str).str.lower() == "true") & (pd.to_datetime(rc.date) >= self.test[0])]
                r = r.iloc[int(self.rng.integers(0, len(r)))]
                p = r.plant[-1]; D = pd.Timestamp(r.date)
                if (p, D) not in self.busy and (p, D - pd.Timedelta(days=1)) not in self.busy and (p, D + pd.Timedelta(days=1)) not in self.busy:
                    self.busy.add((p, D)); break
            P = self.plants[p]
            rooms = [x for x in P.points if P.roles[x] in ("cold_room", "freezer") and (p, x) not in CYCLED and np.nanmedian(P.raw[P.all_donors[0]].loc[x]) < 30]
            rooms = rooms or [x for x in COLD[p] if x in P.idx]
            pid = pick(self.rng, [x for x in rooms if not self.conflicts(p, [x], D, D)] or rooms)
            t0 = pd.Timestamp(r.arrived_at_door)
            self.add(p, pid, t0, t0 + pd.Timedelta(minutes=90), lambda v, m, d=dT: v + d * np.minimum(1, np.minimum(m, 90 - m) / 20))
            self.label(type="delivery_warmup", size=size, size_value=f"+{dT}F for 90 min", plant=p, points=[pid], start=t0,
                       end=t0 + pd.Timedelta(minutes=90), should_alert=False, timescale="hours", match_rules=[],
                       note=f"warm-up after temperature-controlled receipt {r.receipt_id}")

    def data_problems(self):
        # Plants B and C only: Plant A's receiver and QFM slow faults run through most of the scoring period.
        for p in ["B", "C"]:
            D = self.free_day(p, pts=["*"])
            reports = sorted(self.plants[p].cov.report.unique())
            rep = reports[int(self.rng.integers(0, len(reports)))]
            self.missing.add((p, D, rep))
            pts = sorted(self.plants[p].inv[self.plants[p].inv.report.str.contains(rep, regex=False)].point_id)
            self.label(type="missing_report", size="n/a", size_value=rep, plant=p, points=pts, start=D, end=D + pd.Timedelta(hours=23, minutes=59),
                       should_alert=False, timescale="hours", match_rules=[], note=f"report '{rep}' not exported")
        for p in [pick(self.rng, ["B", "C"])]:
            D = self.free_day(p, pts=["*"])
            t0 = D + pd.Timedelta(hours=14)
            for pid in self.plants[p].points:
                self.add(p, pid, t0, D + pd.Timedelta(days=1), lambda v, m: v * 0)
            self.label(type="zero_filled_hours", size="n/a", size_value="14:00-23:59", plant=p, points=["*"], start=t0, end=D + pd.Timedelta(hours=23, minutes=59),
                       should_alert=False, timescale="hours", match_rules=[], note="controller export writes 0.0 after 14:00 (E08 shape)")

    def n_per_size(self):
        return int(self.rng.integers(1, 3)) if self.blind else 2

    def inject(self):
        # Slow faults first (they add to the series); faults that set a value (empty receiver, broken sensors,
        # zero-filled hours) come after, so they are not shifted by a slow drift.
        self.peak_rising()
        w = self.receiver_slow_drop()
        self.ammonia_growing(w)
        sig = jun9_signature()
        self.receiver_empty(sig); self.compressor_trip(); self.food_safety(); self.ammonia_reading()
        self.washdown(); self.delivery(); self.broken_sensors(); self.data_problems()
        self.calibration_due()
        if self.compressor_faults: self.compressor_slow()

    def compressor_slow(self, days=28, rest=14):
        """Plant B compressor slow faults (Phase 3). Each is added only in 15-minute slots where the machine runs (motor
        load > 5%), after all other faults; each machine gets three, one at a time, with 14 quiet days after each."""
        P = self.plants["B"]
        kinds = [("compressor_wear", "motor_load", [("small", 0.05), ("medium", 0.1), ("large", 0.2)], " % FLA/day", "ramp",
                  "motor load creeps at the same slide valve (E18 shape: C-03 about 86 -> 93% FLA in 9 weeks)"),
                 ("oil_filter", "filter_diff_pres", [("small", 0.03), ("medium", 0.06), ("large", 0.12)], " psid/day", "ramp",
                  "oil filter differential rises, oil pump pressure 0.4 psi lower per psid (C-02 July-September pattern)"),
                 ("oil_hot", "oil_sep_temp", [("small", 1.0), ("medium", 2.0), ("large", 3.0)], "F", "step",
                  "oil separator runs hotter from a return to service (E16 shape: C-01 about +3F)")]
        machines = [c for c in ["c01", "c02", "c03"] if f"motor_load_{c}" in P.idx]
        combos = [(k, sz) for k in kinds for sz in k[2]]                  # 9 faults: 3 types x 3 sizes
        order = self.rng.permutation(len(combos))
        per = -(-len(combos) // len(machines))
        for j, c in enumerate(machines):                                  # each machine: faults back to back, in random order
            start = self.test[int(self.rng.integers(0, 5))]
            for (typ, reading, sizes, unit, shape, note), (size, rate) in [combos[i] for i in order[j * per:(j + 1) * per]]:
                on_i, tgt = P.idx[f"motor_load_{c}"], [f"{reading}_{c}"] + ([f"oil_pump_pres_{c}"] if typ == "oil_filter" else [])
                for k in range(days):
                    Q = self.Q.get(("B", start + pd.Timedelta(days=k)))
                    if Q is None: continue
                    on = Q[on_i] > 5
                    add = rate * (k + np.arange(96) / 96) if shape == "ramp" else np.full(96, rate)
                    Q[P.idx[tgt[0]]] += np.where(on, add, 0)
                    if typ == "oil_filter": Q[P.idx[tgt[1]]] -= np.where(on, 0.4 * add, 0)
                self.label(type=typ, size=size, size_value=f"{rate}{unit}", plant="B", points=tgt, start=start,
                           end=start + pd.Timedelta(days=days - 1, hours=23), should_alert=True, timescale="days",
                           match_rules=["comp_health", "drift", "sudden"], note=f"{c.upper()}: {note}; {days} days, then repaired")
                start = start + pd.Timedelta(days=days + rest)

    def calibration_due(self):
        """Real calibration due dates that fall in the scoring period are true A6 alerts (known from the table)."""
        cal = DETECTORS.assign(due=pd.to_datetime(DETECTORS.calibration_due))
        for (plant, due), g in cal[(cal.due >= self.test[0]) & (cal.due <= self.test[-1])].groupby(["plant", "due"]):
            self.label(type="calibration_overdue", size="n/a", size_value=f"due {due:%Y-%m-%d}", plant=plant[-1], points=list(g.detector_id),
                       start=due, end=due + pd.Timedelta(hours=23), should_alert=True, timescale="days", match_rules=["A6_calibration_overdue"],
                       note="not injected: the real calibration table's due date falls in the simulated period")

    # ---------- write a cleaned-format dataset ----------
    def write(self, data_dir):
        ctrl = data_dir / "Controller Data (cleaned)"
        for p, P in self.plants.items():
            hrows, srows, crows = [], [], []
            for D in self.days:
                donor = self.donor[(p, D)]; ds = D.strftime("%Y-%m-%d")
                Q = self.Q[(p, D)]
                hourly = Q[:, ::4].copy()
                hourly[np.isclose(Q[:, ::4], -459.67)] = 459.6          # the dead-sensor export quirk (sign dropped)
                rows = P.rows[donor].copy()
                drop = rows.report.isin([r for (pp, dd, r) in self.missing if pp == p and dd == D])
                rows = rows[~drop].copy()
                C = P.covrows[donor].copy(); C["date"] = ds; C["month_type"] = "simulated (test bench)"
                miss = C.report.isin([r for (pp, dd, r) in self.missing if pp == p and dd == D])
                C.loc[miss, "present"] = False; C.loc[miss, "note"] = "missing from export"; C.loc[~miss, "note"] = np.nan
                crows.append(C)
                if rows.empty: continue                                  # the plant's only report is missing that day
                meas = ~rows.is_setpoint
                ii = rows.point_id.map(P.idx)
                ok = meas & ii.notna()
                rows.loc[ok, "value_raw"] = hourly[ii[ok].astype(int).to_numpy(), rows.hour[ok].to_numpy()]
                rows["date"], rows["source_file"], rows["source_folder"], rows["date_corrected"] = ds, SIM_FILE.format(p=p, d=ds), "Simulated test bench", False
                rows["timestamp"] = ds + " " + rows.hour.map(lambda h: f"{h:02d}:00")
                # Cleaning flags, exactly as build.py, plus the intake's general zero-fill check (bench v3; --build-py-only
                # leaves it out, as in bench v1 and v2).
                keys = ["plant", "report", "point_id", "point", "unit", "is_setpoint", "compressor", "source_file"]
                g = rows.groupby(["report", "point_id"], sort=False)
                first = g.head(1).reset_index(drop=True)
                H = np.vstack(g.value_raw.apply(lambda s: s.to_numpy(float)).to_numpy())
                zf = None if self.build_py_only else zero_fill_mask(first[keys], H, self.never_zero)[0]
                clean, flag, masks = flag_day_rows(first[keys], H, extra_zero_fill=zf)
                rows["value_clean"] = clean.ravel(); rows["quality_flag"] = flag.ravel()
                hrows.append(rows)
                # Daily summary from the 15-minute data.
                S = P.srows[donor].copy()
                S = S[~S.report.isin([r for (pp, dd, r) in self.missing if pp == p and dd == D])].copy()
                S = S.set_index(["report", "point_id"]).reindex(pd.MultiIndex.from_frame(first[["report", "point_id"]])).reset_index()
                for c in ["plant", "point", "point_label", "is_setpoint", "measures_point", "compressor", "unit"]:
                    S[c] = first[c].to_numpy()
                times = pd.date_range("00:00", periods=96, freq="15min").strftime("%H:%M")
                for i, (rep, pid, is_sp) in enumerate(zip(first.report, first.point_id, first.is_setpoint)):
                    if is_sp or pid not in P.idx: continue
                    q = Q[P.idx[pid]]
                    S.at[i, "high_raw"], S.at[i, "high_time"] = round(float(q.max()), 2), times[int(q.argmax())]
                    S.at[i, "low_raw"], S.at[i, "low_time"] = round(float(q.min()), 2), times[int(q.argmin())]
                    S.at[i, "avg_raw"] = round(float(q.mean()), 2)
                dq, blank_all, blank_avg = summary_flags(masks)
                for c in ["high", "low", "avg"]: S[f"{c}_clean"] = S[f"{c}_raw"]
                S.loc[blank_all, ["high_clean", "low_clean", "avg_clean"]] = np.nan
                S.loc[blank_avg, "avg_clean"] = np.nan
                cl = pd.DataFrame(clean)
                S["n_valid_hours"] = cl.notna().sum(1).to_numpy(); S["hourly_mean_clean"] = cl.mean(1).round(2).to_numpy()
                S["hourly_min_clean"] = cl.min(1).to_numpy(); S["hourly_max_clean"] = cl.max(1).to_numpy()
                S["quality_flag"] = dq; S["date"] = ds; S["source_file"] = SIM_FILE.format(p=p, d=ds); S["source_folder"] = "Simulated test bench"
                S["date_corrected"] = False
                srows.append(S)
            out = ctrl / f"Plant {p}"; out.mkdir(parents=True, exist_ok=True)
            pd.concat([P.h] + hrows, ignore_index=True)[P.h.columns].to_csv(out / f"Plant{p}_hourly_long.csv", index=False)
            pd.concat([P.s] + srows, ignore_index=True)[P.s.columns].to_csv(out / f"Plant{p}_daily_summary.csv", index=False)
            pd.concat([P.cov] + crows, ignore_index=True)[P.cov.columns].to_csv(out / f"Plant{p}_coverage.csv", index=False)
            P.inv.to_csv(out / f"Plant{p}_point_inventory.csv", index=False)
        opsd = data_dir / "05 Operations Context (cleaned)"; opsd.mkdir(parents=True, exist_ok=True)
        for f in cfg.OPS.glob("*.csv"):
            key = next((k for k, v in OPS_FILES.items() if v == f.name), None)
            real = pd.read_csv(f)
            df = pd.concat([real, self.ops[key][real.columns]], ignore_index=True) if key else real
            df.to_csv(opsd / f.name, index=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--blind", action="store_true")
    ap.add_argument("--labels-dir", default=str(Path.home() / "cci_blind_labels"))
    ap.add_argument("--compressor-faults", action="store_true")
    ap.add_argument("--build-py-only", action="store_true", help="cleaning flags of build.py only (bench v1/v2: no intake zero-fill check)")
    # 56 days: the rolling baseline needs 8 weekend days plus 7 rejected days before it re-learns a new level.
    ap.add_argument("--burn-in", type=int, default=56)
    ap.add_argument("--test-days", type=int, default=140)
    a = ap.parse_args()
    seed = a.seed if a.seed is not None else secrets.randbits(32)
    run_dir = cfg.OUT / "sim" / a.run
    run_dir.mkdir(parents=True, exist_ok=True)
    b = Bench(seed, a.burn_in, a.test_days, a.blind, a.compressor_faults, a.build_py_only)
    b.inject()
    b.write(run_dir / "data")
    labels = pd.DataFrame(b.labels)
    labels["run"], labels["seed"] = a.run, seed
    if a.blind:
        ld = Path(a.labels_dir).expanduser(); ld.mkdir(parents=True, exist_ok=True)
        lab_path = ld / f"{a.run}_labels.csv"
    else:
        lab_path = run_dir / "labels.csv"
    labels.to_csv(lab_path, index=False)
    manifest = {"run": a.run, "blind": a.blind, "sim_start": str(b.days[0].date()), "test_start": str(b.test[0].date()),
                "test_end": str(b.days[-1].date()), "burn_in_days": a.burn_in, "test_days": a.test_days,
                "labels": str(lab_path) if not a.blind else "kept outside the repo by the project lead", "faults": len(labels)}
    if a.compressor_faults: manifest["compressor_faults"] = True
    manifest["intake_zero_fill_check"] = not a.build_py_only
    if not a.blind: manifest["seed"] = seed
    import hashlib
    manifest["bench_code_sha256"] = {f: hashlib.sha256((HERE / f).read_bytes()).hexdigest()[:16] for f in ["simulate.py", "cleaning_rules.py", "score_sim.py"]}
    manifest["models_frozen_v3"] = (SYS / "frozen" / "v3_fingerprints.csv").exists()
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"simulated {len(b.days)} days per plant ({b.days[0].date()} to {b.days[-1].date()}; scoring from {b.test[0].date()})")
    if a.blind:
        print(f"blind run: {len(labels)} faults injected; labels and seed written only to {lab_path}")
    else:
        print(f"open run (seed {seed}): {len(labels)} faults; labels in {lab_path}")
        print(labels.groupby(["type", "size"]).size().unstack(fill_value=0).to_string())


if __name__ == "__main__":
    main()
