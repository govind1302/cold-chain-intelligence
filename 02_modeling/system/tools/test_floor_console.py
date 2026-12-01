"""Phase 6 end-to-end test of the floor console in headless Chrome (Chrome's DevTools protocol over websocket-client;
no extra packages).

  python tools/test_floor_console.py --date 2026-09-30

  1 start server.py on a test port on the working data (outputs/live)
  2 phone size: open the Data screen, put the night's raw export files in its file input, press "Upload and run" and wait
    for the server's run (run_night.py) and for the console to show it
  3 phone and desktop sizes: open every screen (Today, To do for each plant, every alert, Rooms for each plant, every
    sensor, gas detectors, Data, the print summary) with every "More details" opened, and check
      - no console errors, exceptions or failed requests, and no sideways scrolling
      - every number shown is tagged (data-k) and equals the source tables (hourly data and normals, the forecast, the
        alert tables, the operations records, the detector calibration table, the server's files); visible text with a
        digit that is not a tagged number, a name or a fixed constant (41°F, 72 hours) fails
      - every chart's plotted series equal the source data
      - every alert active that day is on the To do screen; the forecast list equals the forecast table
  4 acknowledgements: "I'm on it" with a note survives a reload and is in acknowledgements.json; "Fixed" moves the alert
    to Done. The test's presses are removed from acknowledgements.json at the end.
  5 the night's morning-package alerts after the upload equal the ones before it (the same files were run again)
Screenshots go to --shots.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import websocket

SYS = Path(__file__).resolve().parents[1]
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SIZES = {"phone": dict(width=390, height=844, deviceScaleFactor=2, mobile=True),
         "desktop": dict(width=1366, height=900, deviceScaleFactor=1, mobile=False)}
SCHEME = {"phone": "dark", "desktop": "light"}          # each size in one colour scheme, so both themes are seen

COLLECT = r"""(() => {
  document.querySelectorAll("details").forEach(d => d.open = true);
  const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const nums = [...document.querySelectorAll("[data-k]")].filter(vis).map(e => ({k: e.dataset.k, t: e.textContent}));
  const bad = [], w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) {
    const n = w.currentNode, el = n.parentElement;
    if (!/\d/.test(n.nodeValue) || !el || el.closest("script,style,.tip") || !vis(el)) continue;
    if (!el.closest("[data-k],[data-name],[data-const],[data-axis]")) bad.push(n.nodeValue.trim().slice(0, 100));
  }
  const names = [...document.querySelectorAll("[data-name]")].filter(vis).map(e => ({k: e.dataset.name, t: e.textContent}));
  const consts = [...document.querySelectorAll("[data-const]")].filter(vis).map(e => ({k: e.dataset.const, t: e.textContent}));
  const plots = [...document.querySelectorAll("svg[data-plot]")].map(s => JSON.parse(s.dataset.plot));
  const cards = [...document.querySelectorAll(".card[data-id]")].map(c => ({id: c.dataset.id, group: c.closest(".cards").previousElementSibling.textContent.trim()}));
  return {nums, bad, names, consts, plots, cards, sideways: document.documentElement.scrollWidth - window.innerWidth,
          main: document.querySelector("main").innerText};
})()"""


def fdate(d):
    x = datetime.strptime(str(d)[:10], "%Y-%m-%d"); return f"{x.day} {x:%b}"


def fday(d):
    x = datetime.strptime(str(d)[:10], "%Y-%m-%d"); return f"{x:%a} {x.day} {x:%b}"


def num(text):
    t = text.strip()
    if t in ("–", ""): return None
    m = re.match(r"^-?\d+(\.\d+)?", t)
    return float(m[0]) if m else "unparsed"


class Page:
    """One Chrome tab over the DevTools protocol; collects console errors, exceptions and failed requests."""

    def __init__(self, port):
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list")); break
            except OSError:
                time.sleep(0.1)
        url = next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"]
        self.ws = websocket.create_connection(url, timeout=120, suppress_origin=True)
        self.n, self.errors = 0, []
        for m in ["Runtime.enable", "Log.enable", "Page.enable", "Network.enable", "DOM.enable"]: self.call(m)

    def _event(self, m):
        meth, p = m.get("method"), m.get("params", {})
        if meth == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]; self.errors.append("exception: " + d.get("exception", {}).get("description", d.get("text", "")))
        elif meth == "Runtime.consoleAPICalled" and p["type"] in ("error", "warning", "assert"):
            self.errors.append(f"console.{p['type']}: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p["args"]))
        elif meth == "Log.entryAdded" and p["entry"]["level"] in ("error", "warning"):
            self.errors.append(f"log {p['entry']['level']}: {p['entry']['text']} {p['entry'].get('url', '')}")
        elif meth == "Network.responseReceived" and p["response"]["status"] >= 400:
            self.errors.append(f"HTTP {p['response']['status']}: {p['response']['url']}")
        elif meth == "Network.loadingFailed" and not p.get("canceled"):
            self.errors.append(f"request failed: {p.get('errorText')}")

    def call(self, method, **params):
        self.n += 1; i = self.n
        self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == i:
                if "error" in m: raise RuntimeError(f"{method}: {m['error']}")
                return m.get("result", {})
            self._event(m)

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r: raise RuntimeError(f"test expression failed: {r['exceptionDetails']}")
        return r["result"].get("value")

    def drain(self, seconds):
        end = time.time() + seconds; self.ws.settimeout(0.1)
        while time.time() < end:
            try: self._event(json.loads(self.ws.recv()))
            except websocket.WebSocketTimeoutException: pass
        self.ws.settimeout(120)

    def wait(self, expr, timeout=30):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if self.js(expr): return
            except RuntimeError:                      # the page is still loading (no body yet)
                pass
            self.drain(0.15)
        raise TimeoutError(expr)

    def size(self, name):
        self.call("Emulation.setDeviceMetricsOverride", **SIZES[name])
        self.call("Emulation.setTouchEmulationEnabled", enabled=SIZES[name]["mobile"])
        self.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": SCHEME[name]}])

    def view(self, base, h):
        """Show a screen of the console and wait until it has rendered."""
        if self.js("location.origin + location.pathname") != base + "/":
            self.call("Page.navigate", url=f"{base}/{h}")
        else:
            self.js(f"location.hash = {json.dumps(h)}")
        self.wait(f"document.body.dataset.view === {json.dumps(h)}")
        self.drain(0.05)

    def shot(self, path):
        Path(path).write_bytes(base64.b64decode(self.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)["data"]))


class Truth:
    """The source tables, read independently of the console's day file where the number comes from data."""

    def __init__(self, live, day):
        sys.path.insert(0, str(SYS))
        os.environ.update(CCI_CLEAN_DIR=str(live / "data"), CCI_OUT_DIR=str(live / "outputs"), CCI_TEST_END=day)
        import config as cfg
        import detect
        import intake
        self.cfg, self.detect, self.intake, self.live, self.day = cfg, detect, intake, live, day
        out, ops = live / "outputs", live / "data" / "05 Operations Context (cleaned)"
        nxt = (pd.Timestamp(day) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        ef = pd.read_pickle(out / "expected_final.pkl")
        self.ef = ef[ef.date.isin([day, nxt])].set_index(["plant_code", "point_id", "timestamp"]).sort_index()
        self.names = ef.drop_duplicates(["plant_code", "point_id"]).set_index(["plant_code", "point_id"]).point
        today = ef[ef.date == day]
        self.roles = {(p, i): detect.role(p, i, u) for p, i, u in today[["plant_code", "point_id", "unit"]].drop_duplicates().itertuples(index=False)}
        fh = pd.read_pickle(out / "forecast_hourly.pkl")
        fh = fh[fh.D == pd.Timestamp(day)]
        self.fc = fh.assign(slot=(fh.k - 1) * 24 + fh.timestamp.dt.hour).set_index(["plant_code", "point_id", "slot"])[["fc", "lo", "hi"]]
        self.ev = pd.read_csv(out / "alerts_events.csv", parse_dates=["start", "end"])
        self.extra = pd.concat([pd.read_csv(out / f, parse_dates=["start", "end"]) for f in
                                ["alerts_ammonia.csv", "alerts_setpoint.csv", "alerts_ops.csv", "alerts_compressor.csv"] if (out / f).exists()], ignore_index=True)
        self.slow = pd.read_csv(out / "alerts_slow.csv")
        self.cal = pd.read_csv(ops / "ammonia_detector_calibration_status_2026-09-30.csv")
        nh3 = pd.read_csv(ops / "ammonia_detector_events_2026-04_to_09.csv")
        self.nh3 = nh3[nh3.timestamp.str[:10] == day].reset_index(drop=True)
        self.doors = pd.read_csv(ops / "dock_door_events_2026-04_to_09.csv")
        self.recv = pd.read_csv(ops / "receiving_log_2026-04_to_09.csv")
        self.cov = {p: pd.read_csv(live / "data" / "Controller Data (cleaned)" / f"Plant {p}" / f"Plant{p}_coverage.csv").query("date == @day") for p in "ABC"}
        n = pd.read_csv(out / "data_health_notices.csv")
        self.notices = n[n.date == day].reset_index(drop=True)
        self.j = json.loads((live / "app" / "data" / "days" / f"{day}.json").read_text())
        self.alerts = {a["exception_id"]: a for a in self.j["alerts"]}
        self.slows = {s["id"]: s for s in self.j["slow"]}
        ex = pd.read_pickle(out / "expected_hourly.pkl")[["plant_code", "point_id", "timestamp", "fixedw_med"]]
        self.fixed = ex[ex.timestamp.dt.strftime("%Y-%m-%d") == day]
        self.today = today
        self.refresh()

    def refresh(self):
        self.acks = {}
        f = self.live / "acknowledgements.json"
        for x in (json.loads(f.read_text())["history"] if f.exists() else []):
            if x["action"] == "clear": self.acks.pop(x["id"], None)
            else: self.acks[x["id"]] = x
        self.status = json.load(urllib.request.urlopen(f"{BASE}/status"))
        self.runs = json.loads((self.live / "server_runs.json").read_text()) if (self.live / "server_runs.json").exists() else []

    # ---- hourly data, normals, forecast ----
    def hour(self, p, pid, h):
        ts = pd.Timestamp(self.day) + pd.Timedelta(hours=h)
        return self.ef.loc[(p, pid, ts)]

    def value(self, p, pid, h):
        r = self.hour(p, pid, h)
        return r.value_clean if r.usable and not pd.isna(r.value_clean) else None

    def current(self, p, pid):
        for h in range(23, -1, -1):
            v = self.value(p, pid, h)
            if v is not None: return v, h
        return None, None

    def fcv(self, p, pid, slot, w):
        try: return self.fc.loc[(p, pid, slot), w]
        except KeyError: return None

    def fmax(self, p, pid, w):
        v = [self.fcv(p, pid, s, w) for s in range(24)]; v = [x for x in v if x is not None and not pd.isna(x)]
        return max(v) if v else None

    # ---- alerts ----
    def groups(self):
        """The grouping rule written out again: todo = notifies today, open = already known, done = Fixed / False alarm."""
        out = []
        for a in self.j["alerts"]:
            out.append((a["exception_id"], a["plant"][-1], a["status"] in ("new", "getting worse")))
        for s in self.j["slow"]:
            out.append((s["id"], s["plant"][-1], bool(s["new_today"])))
        g = {}
        for i, p, notify in out:
            k = self.acks.get(i)
            g[i] = (p, "done" if k and k["action"] in ("fixed", "false_alarm") else "todo" if notify else "open")
        return g

    def source_row(self, aid):
        """The alert's own row in the rule outputs (alerts_events.csv for controller alerts, else the module's table)."""
        if aid in self.slows:
            s = self.slows[aid]
            r = self.slow[(self.slow.plant_code == s["plant"][-1]) & (self.slow.point_id == s["sensor"]) & (self.slow.rule == s["rule"]) & (self.slow.start == s["since"])]
            return "slow", r.iloc[0]
        a = self.alerts[aid]
        start, pts = pd.Timestamp(a["window"][0]), aid.split("__")[2]     # the id carries the first three points
        first3 = lambda s: "+".join([x for x in str(s).split(",") if x and x != "nan"][:3]) or "compressors"
        if a.get("family") is None:
            r = self.ev[(self.ev.plant_code == a["plant"][-1]) & (self.ev.start == start) & (self.ev.points.map(first3) == pts)]
            assert len(r) == 1, f"{aid}: {len(r)} matching rows in alerts_events.csv"
            return "controller", r.iloc[0]
        r = self.extra[(self.extra.plant_code == a["plant"][-1]) & (self.extra.rule == a["rule"]) & (self.extra.start == start) & (self.extra.points.map(first3) == pts)]
        assert len(r) == 1, f"{aid}: {len(r)} matching rows in the alert tables"
        return "extra", r.iloc[0]

    def alert_num(self, aid, i):
        it = self.alerts.get(aid) or self.slows[aid]
        f, (kind, r) = it["floor"], self.source_row(aid)
        role, p = f["nums"][i][2], it["plant"][-1]
        rule = it["rule"]
        if kind == "controller":
            if rule == "comp_trip":
                t = r.start - pd.Timedelta(hours=1) if role == "before" else r.start
                return sum((lambda x: x.value_clean if x.usable else 0)(self.ef.loc[("B", f"motor_load_c0{k}", t)]) for k in range(1, 5))
            ts, sensor = pd.Timestamp(f["at"]), f["sensor"]
            assert r.start <= ts <= r.end and sensor in str(r.points).split(","), f"{aid}: reading {ts} {sensor} outside the alert"
            x = self.ef.loc[(p, sensor, ts)]
            return (x.value_clean if x.usable else None) if role == "value" else x.exp_med
        if kind == "slow":
            d = [float(v) for v in re.findall(r"[-+]?\d+\.?\d*", r.detail)]
            if rule in ("peak_rising", "peak_trend"): return d[0] if role in ("value", "rate") else d[1]
            g = self.today.merge(self.fixed, on=["plant_code", "point_id", "timestamp"])
            g = g[(g.plant_code == p) & (g.point_id == it["sensor"])].copy()
            g["judged"] = self.detect.judged_state(g)
            g = g[g.usable & g.judged & g.fixedw_med.notna()]
            return g.value_clean.mean() if role == "value" else g.fixedw_med.mean()
        det = r.detail
        if rule == "dock_door_open_long":
            door = re.match(r"Door (\S+)", det)[1]
            dd = self.doors[(self.doors.plant == f"Plant {p}") & (self.doors.door == door) & (pd.to_datetime(self.doors.opened) == r.start)]
            return round(dd.open_minutes.iloc[0])
        if rule == "receipt_temp_out_of_spec":
            rid = [x[8:] for x in str(r.points).split(",") if x.startswith("receipt_")][-1]
            if role == "value": return self.recv[self.recv.receipt_id == rid].product_temp_at_receipt_F.iloc[0]
            return float(re.search(rf"{rid} [^;]*?\(limit (-?\d+\.?\d*)F", det)[1])
        if rule == "A6_calibration_overdue":
            c = self.cal[(self.cal.plant == f"Plant {p}") & (self.cal.calibration_due <= self.day) & (self.cal.last_calibration < self.cal.calibration_due)]
            return len(c) if role == "count" else c.calibration_due.max()
        if rule == "comp_health": return abs(r.peak_value)
        if rule == "dock_door_repeated":
            m = re.search(r"more than (\d+) min on (\d+) days in the last (\d+)", det)
            return int(m[{"limit": 1, "days": 2, "window": 3}[role]])
        if rule == "setpoint_offset":
            m = re.search(r"against its (-?\d+\.?\d*)F setpoint.*?; ([+-]\d+\.?\d*)F on average", det)
            return abs(float(m[2])) if role == "above" else float(m[1])
        if rule == "A4_growing_leak":
            m = re.search(r"(\d+) detections in the last (\d+) days.*?peak (\d+\.?\d*) ppm", det)
            return {"count": int(m[1]), "window": int(m[2]), "peak": r.peak_value}[role]
        if rule == "A5_possible_loss":
            m = re.search(r"receiver level averaged (\d+\.?\d*)% .*?low of (\d+\.?\d*)%", det)
            return float(m[1] if role == "value" else m[2])
        if rule in ("A1_idlh", "A2_alarm", "A3_warning"):
            return r.peak_value if role == "value" else float(re.search(r"\(warning (\d+\.?\d*)", det)[1])
        if rule == "A7_trip_with_ammonia": return r.peak_value
        return f"no check for {rule}"

    # ---- one key ----
    def expect(self, k):
        """(value, kind) for a tagged number: kind "n" compares numbers, "t" compares text."""
        p = k.split("|")
        d = self.day
        if p[0] == "day": return fday(p[1]) if p[1] == d else f"wrong day {p[1]}", "t"
        if p[0] == "pday": return fday(d), "t"
        if p[0] in ("sv", "sn", "sz"):
            r = self.hour(p[1], p[2], int(p[3]))
            return {"sv": self.value(p[1], p[2], int(p[3])), "sn": r.exp_med, "sz": r.z}[p[0]], "n"
        if p[0] == "cur": return self.current(p[1], p[2])[0], "n"
        if p[0] == "curh": return f"{self.current(p[1], p[2])[1]:02d}:00", "t"
        if p[0] == "f": return self.fcv(p[1], p[2], int(p[3]), p[4]), "n"
        if p[0] == "fmax": return self.fmax(p[1], p[2], p[3]), "n"
        if p[0] == "hour": return f"{int(p[1]):02d}:00", "t"
        if p[0] == "fday": return fday((pd.Timestamp(d) + pd.Timedelta(days=int(p[1]))).strftime("%Y-%m-%d")), "t"
        if p[0] == "al":
            v = self.alert_num(p[1], int(p[2]))
            unit = (self.alerts.get(p[1]) or self.slows[p[1]])["floor"]["nums"][int(p[2])][1]
            return (fdate(v), "t") if unit == "date" else (v, "n")
        if p[0] == "alstart":
            return self.source_row(p[1])[1].start.strftime("%H:%M"), "t"
        if p[0] == "alsince":
            kind, r = self.source_row(p[1])
            return fdate(r.start if kind == "slow" else r.start.strftime("%Y-%m-%d")), "t"
        if p[0] == "altext":
            kind, r = self.source_row(p[1]); return (r.detail[:90] if kind == "extra" else ""), "t"
        if p[0] in ("win0", "win1"):
            r = self.source_row(p[1])[1]; return (r.start if p[0] == "win0" else r.end).strftime("%Y-%m-%d %H:%M"), "t"
        if p[0] == "evidence":
            kind, r = self.source_row(p[1])
            if kind == "extra": return r.detail, "t"
            if kind == "slow": return {round(abs(float(v)), 1) for v in re.findall(r"[-+]?\d+\.?\d*", r.detail)}, "e"
            a = self.alerts[p[1]]
            ok = {round(abs(v), 1) for rd in a["readings"] for v in (rd["value"], rd["expected"], rd["z"], rd.get("before")) if v is not None}
            return ok | {round(abs(n[0]), 1) for n in a["floor"]["nums"] if isinstance(n[0], (int, float))}, "e"
        if p[0] == "check":
            kind, r = self.source_row(p[1])
            return (r.what_to_check if kind == "extra" else (self.alerts.get(p[1]) or self.slows[p[1]])["what_to_check"]), "t"
        if p[0] == "rd":
            rd = self.alerts[p[1]]["readings"][int(p[2])]
            x = self.ef.loc[(self.alerts[p[1]]["plant"][-1], rd["sensor"], pd.Timestamp(rd["ts"]))]
            if p[3] == "ts": return rd["ts"], "t"
            return {"value": x.value_clean if x.usable else None, "expected": x.exp_med, "z": x.z}[p[3]], "n"
        if p[0] in ("ackat", "ackdate"):
            a = self.acks[p[1]]; return (a["at"][11:16] if p[0] == "ackat" else fdate(a["date"])), "t"
        if p[0] == "cnt":
            g = self.groups()
            if p[1] in ("todo", "open", "done"):
                return sum(1 for pl, grp in g.values() if grp == p[1] and (p[2] == "all" or pl == p[2])), "n"
            if p[1] == "missing": return int((~self.cov[p[2]].present).sum()), "n"
            if p[1] == "role": return sum(1 for (pl, i), rl in self.roles.items() if pl == p[2] and rl == p[3]), "n"
        if p[0] == "nh3":
            if p[1] == "count": return len(self.nh3), "n"
            if p[1] == "peak": return self.nh3.peak_ppm.max(), "n"
            if p[1] == "warn": return self.cal.warning_ppm.min(), "n"
            if p[1] == "overdue": return int(((self.cal.last_calibration <= d) & (self.cal.calibration_due <= d)).sum()), "n"
        if p[0] == "nh3n": return int((self.nh3.detector_id == p[1]).sum()), "n"
        if p[0] == "nh3pk": return self.nh3[self.nh3.detector_id == p[1]].peak_ppm.max(), "n"
        if p[0] == "nh3t": return self.nh3.timestamp[int(p[1])][11:16], "t"
        if p[0] == "nh3ppm": return self.nh3.peak_ppm[int(p[1])], "n"
        if p[0] == "nh3min": return self.nh3.duration_min[int(p[1])], "n"
        if p[0] == "cal":
            c = self.cal.set_index("detector_id").loc[p[1]]; return fdate(c.last_calibration if p[2] == "last" else c.calibration_due), "t"
        if p[0] == "calasof": return fdate("2026-09-30"), "t"
        if p[0] == "health": return self.notices.detail[int(p[1])], "t"
        # ---- Data screen: server state and the files ----
        st = self.status
        last = self.runs[-1] if self.runs else None
        if p[0] in ("latest", "latest2"): return fday(max(c.date.max() for c in (pd.read_csv(self.live / "data" / "Controller Data (cleaned)" / f"Plant {x}" / f"Plant{x}_coverage.csv") for x in "ABC"))), "t"
        if p[0] == "last":
            src = st["last_run"]
            if last and src["finished"] == last["finished"]: src = last
            return {"date": fday(src["date"]), "finished": src["finished"][:16], "seconds": src["seconds"]}[p[1]], ("n" if p[1] == "seconds" else "t")
        if p[0] == "night":
            m = self.live / "nights" / st["night"]["date"] / "manifest.json"
            return (fday(st["night"]["date"]) if p[1] == "date" else datetime.fromtimestamp(m.stat().st_mtime).strftime("%Y-%m-%d %H:%M")), "t"
        if p[0] == "rep":
            r = st["night"]["plants"][p[1]]["reports"][int(p[2])]
            c = self.cov[p[1]].set_index("report").n_points
            return int(c[r["report"]]), "n"
        if p[0] == "filekb":
            f = st["night"]["plants"][p[1]]["files"][int(p[2])]
            path = next(iter(self.live.glob(f"uploads/{st['night']['date']}/*/Plant {p[1]}/{f['name']}")), None)
            return max(1, round(path.stat().st_size / 1024)) if path else "file not found", "n"
        if p[0] in ("repnote", "pnote"):
            pl = st["night"]["plants"][p[1]]
            return (pl["reports"][int(p[2])]["note"] if p[0] == "repnote" else pl["notes"][int(p[2])]), "t"
        if p[0] == "run": return fday(st["run"].get("date", "")), "t"
        if p[0] == "up": return (3, "n") if p[1] == "files" else (fday(d), "t")
        return f"unknown key {k}", "t"


def check_page(tr, res, where, fails, counts):
    """Compare every tagged number, name, constant and chart on one screen with the sources."""
    for x in res["nums"]:
        try:
            want, kind = tr.expect(x["k"])
        except Exception as e:                      # a key the sources cannot answer is a failure, not a crash
            fails.append(f"{where}: {x['k']} = {x['t']!r}: {type(e).__name__}: {e}"); continue
        counts["numbers"] += 1
        if kind == "t":
            if x["t"] != want: fails.append(f"{where}: {x['k']} shows {x['t']!r}, source {want!r}")
        elif kind == "e":
            # evidence sentence: every decimal number in it is one of the alert's checked readings (controller alerts)
            # or one of the numbers in the rule's own record (slow faults)
            extra = [float(v) for v in re.findall(r"[-+]?\d+\.\d+", x["t"]) if round(abs(float(v)), 1) not in want]
            if extra: fails.append(f"{where}: {x['k']} has numbers {extra} not in its source")
        else:
            shown = num(x["t"])
            if want is None or (isinstance(want, float) and np.isnan(want)):
                if shown is not None: fails.append(f"{where}: {x['k']} shows {x['t']!r}, source has no value")
            elif isinstance(want, str):
                fails.append(f"{where}: {x['k']} shows {x['t']!r}: {want}")
            elif shown is None or shown == "unparsed" or abs(shown - round(float(want), 1)) > 0.051:
                fails.append(f"{where}: {x['k']} shows {x['t']!r}, source {want!r}")
    for x in res["bad"]: fails.append(f"{where}: untagged number in text {x!r}")
    for x in res["consts"]:
        counts["constants"] += 1
        if x["t"] != {"41": "41°F", "72": "72 hours"}[x["k"]]: fails.append(f"{where}: constant {x}")
    for x in res["names"]:
        counts["names"] += 1
        k = x["k"].split("|")
        if len(k) == 2 and k[0] in "ABC" and len(k[0]) == 1:
            if tr.names.get((k[0], k[1])) != x["t"]: fails.append(f"{where}: name {x['k']} shows {x['t']!r}, inventory {tr.names.get((k[0], k[1]))!r}")
        elif k[0] == "det" and x["t"] != k[1]: fails.append(f"{where}: detector {x}")
        elif k[0] == "loc" and tr.cal.set_index("detector_id").location[k[1]] != x["t"]: fails.append(f"{where}: location {x}")
        elif k[0] == "room":
            it = tr.alerts.get(k[1]) or tr.slows.get(k[1])
            if not it or it["floor"]["room"] != x["t"]: fails.append(f"{where}: room {x}")
            elif it["floor"].get("sensor") and tr.names.get((it["plant"][-1], it["floor"]["sensor"])) != x["t"]: fails.append(f"{where}: room name {x}")
        elif k[0] == "rule":
            kind, r = tr.source_row(k[1])
            if x["t"] != (r.rules.replace(",", ", ") if kind == "controller" else r.rule): fails.append(f"{where}: rule {x}")
        elif k[0] == "report" and not any(x["t"] in v for v in tr.intake.EXPECTED_REPORTS.values()): fails.append(f"{where}: report {x}")
        elif k[0] == "file" and not re.fullmatch(r"Plant[ABC]_\d{4}-\d\d-\d\d_[\w&-]+\.txt", x["t"]): fails.append(f"{where}: file {x}")
    for pl in res["plots"]:
        counts["charts"] += 1
        p, pid = pl["sensor"].split("|")
        for h in range(24):
            r = tr.hour(p, pid, h)
            for name, want in [("today", tr.value(p, pid, h)), ("normal", r.exp_med),
                               ("lo", r.exp_med - tr.cfg.Z_CUT * r.exp_sig), ("hi", r.exp_med + tr.cfg.Z_CUT * r.exp_sig)]:
                got = pl[name][h]          # the band is drawn from the rounded normal and spread: within 0.15
                if (got is None) != (want is None or pd.isna(want)) or (got is not None and abs(got - want) > 0.16):
                    fails.append(f"{where}: chart {pl['sensor']} {name}[{h}] = {got}, source {want}")
        if pl["fc"] is not None:
            for s in range(72):
                for name, w in [("fc", "fc"), ("fc_lo", "lo"), ("fc_hi", "hi")]:
                    want, got = tr.fcv(p, pid, s, w), pl[name][s]
                    if (got is None) != (want is None or pd.isna(want)) or (got is not None and abs(got - want) > 0.051):
                        fails.append(f"{where}: chart {pl['sensor']} {name}[{s}] = {got}, source {want}")
    if res["sideways"] > 0: fails.append(f"{where}: page scrolls sideways by {res['sideways']}px")


def check_status_paths(day, raw, fails):
    """Status and upload cases the real night cannot show, on a temporary working folder (outputs/live is not touched;
    the run itself is replaced by a stub): a file that cannot be read, a report missing from a file, a plant with no file,
    a wrong file name, mixed nights, an earlier night, a bad date, and acknowledgement input checks."""
    import io
    import server
    tmp, real_start = Path(tempfile.mkdtemp(prefix="cci_status_")), server.start_run
    try:
        server.LIVE = tmp
        for p in "ABC":
            d = tmp / "data" / "Controller Data (cleaned)" / f"Plant {p}"; d.mkdir(parents=True)
            pd.DataFrame({"date": [day]}).to_csv(d / f"Plant{p}_coverage.csv", index=False)
        server.start_run = lambda date, reason: (202, {"started": date, "source": "uploaded files", "warning": ""})
        c, src = server.app.test_client(), {Path(f).name[5]: Path(f) for f in raw}
        lines = src["B"].read_text().splitlines(keepends=True)
        b_cut = "".join(l for i, l in enumerate(lines, 1) if not 185 <= i <= 234)       # Compressor 2 report removed
        assert "Compressor 2 " not in b_cut and "Compressor 3 " in b_cut
        up = lambda files, **form: c.post("/upload", data={"files": [(io.BytesIO(b), n) for b, n in files], **form}, content_type="multipart/form-data")
        r = up([(src["A"].read_bytes(), src["A"].name), (b_cut.encode(), src["B"].name), (b"not an export\n" * 5, f"PlantC_{day}_nightly-export.txt")])
        got = {}
        st = c.get(f"/status?date={day}").get_json()["night"]["plants"]
        for p in "ABC":
            for x in st[p]["reports"]: got[(p, x["report"])] = (x["state"], x["note"])
        want = {("A", "System Monitor Points"): "received", ("A", "Valve Group Report w/Setpoints"): "received",
                ("B", "Compressor 2"): "missing", ("B", "Compressor 1 Readings"): "received", ("C", "Temperature Report"): "unreadable"}
        bad = {k: got.get(k) for k, v in want.items() if got.get(k, ("",))[0] != v}
        aside = [f["set_aside"] for f in st["C"]["files"]]
        print(f"status paths: upload {r.status_code}; A {[got[('A', x)][0] for x in ['System Monitor Points', 'Valve Group Report w/Setpoints']]}, "
              f"B Compressor 2 {got[('B', 'Compressor 2')]}, C {got[('C', 'Temperature Report')]}, C file set aside {aside}")
        if r.status_code != 202 or bad or aside != [True]: fails.append(f"status paths: upload {r.status_code}, wrong states {bad}, set aside {aside}")
        nxt = (pd.Timestamp(day) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        r = up([(src["A"].read_bytes(), f"PlantA_{nxt}_nightly-export.txt")])
        st = c.get(f"/status?date={nxt}").get_json()["night"]["plants"]
        nofile = {p: {x["state"] + ": " + x["note"] for x in st[p]["reports"]} for p in "BC"}
        print(f"status paths: night with only Plant A's file -> B {nofile['B']}, C {nofile['C']}")
        if nofile != {"B": {"missing: no file for this plant"}, "C": {"missing: no file for this plant"}}: fails.append(f"status paths: plants with no file {nofile}")
        prev = (pd.Timestamp(day) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        cases = {"wrong name": up([(b"x", "notes.txt")]).status_code,
                 "mixed nights": up([(b"x", f"PlantA_{day}_nightly-export.txt"), (b"x", f"PlantB_{prev}_nightly-export.txt")]).status_code,
                 "earlier night upload": up([(src["A"].read_bytes(), f"PlantA_{prev}_nightly-export.txt")]).status_code}
        server.start_run = real_start
        cases["earlier night re-run"] = c.post(f"/rerun?date={prev}").status_code
        cases["bad date"] = c.get("/status?date=../../etc").status_code
        cases["ack bad action"] = c.post("/acks", json={"id": "x", "action": "delete"}).status_code
        cases["ack ok"] = c.post("/acks", json={"id": "x", "action": "on_it", "note": "n"}).status_code
        cases["ack kept"] = 200 if c.get("/acks").get_json()["items"].get("x", {}).get("action") == "on_it" else 500
        want = {"wrong name": 400, "mixed nights": 400, "earlier night upload": 409, "earlier night re-run": 409, "bad date": 400,
                "ack bad action": 400, "ack ok": 201, "ack kept": 200}
        print(f"status paths: {cases}")
        if cases != want: fails.append(f"status paths: {cases} (want {want})")
    finally:
        server.start_run = real_start
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="2026-09-30")
    ap.add_argument("--live", default=str(SYS / "outputs" / "live"))
    ap.add_argument("--port", type=int, default=8059)
    ap.add_argument("--shots", default=str(Path(tempfile.gettempdir()) / "cci_floor_shots"))
    a = ap.parse_args()
    live, day, shots = Path(a.live).resolve(), a.date, Path(a.shots)
    shots.mkdir(parents=True, exist_ok=True)
    BASE = f"http://127.0.0.1:{a.port}"
    os.environ.update(CCI_CLEAN_DIR=str(live / "data"), CCI_OUT_DIR=str(live / "outputs"), CCI_TEST_END=day)
    os.environ.setdefault("WORK_DIR", str(live / "_work"))
    sys.path.insert(0, str(SYS))
    import intake
    files = [str(p) for p, _ in intake.raw_files(day, intake.RAW_ROOT)]
    assert files, f"no raw files for {day} in {intake.RAW_ROOT}"
    fails = []
    check_status_paths(day, files, fails)
    ack_file, ack_backup = live / "acknowledgements.json", (live / "acknowledgements.json").read_text() if (live / "acknowledgements.json").exists() else None
    before = pd.read_csv(live / "nights" / day / "alerts.csv") if (live / "nights" / day / "alerts.csv").exists() else None
    server = subprocess.Popen([sys.executable, str(SYS / "server.py"), "--port", str(a.port), "--live", str(live)], cwd=SYS,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    prof = tempfile.mkdtemp(prefix="cci_chrome_")
    chrome = subprocess.Popen([CHROME, "--headless=new", "--remote-debugging-port=9333", f"--user-data-dir={prof}", "--no-first-run",
                               "--no-default-browser-check", "--disable-extensions", "--remote-allow-origins=*", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    counts, pages, t_start = {"numbers": 0, "names": 0, "constants": 0, "charts": 0}, 0, datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        for _ in range(100):
            try: urllib.request.urlopen(f"{BASE}/status"); break
            except OSError: time.sleep(0.2)
        pg = Page(9333)
        # ---- 2: upload through the Data screen (phone size) ----
        pg.size("phone")
        pg.view(BASE, "#/data")
        node = pg.call("DOM.querySelector", nodeId=pg.call("DOM.getDocument")["root"]["nodeId"], selector="#files")["nodeId"]
        pg.call("DOM.setFileInputFiles", nodeId=node, files=files)
        assert pg.js("document.querySelector('#files').files.length") == len(files)
        pg.js("document.querySelector('#upload').click()")
        pg.wait("(document.querySelector('#upmsg')||{}).textContent?.includes('Running') || !!document.querySelector('#running')", timeout=60)
        pg.shot(shots / "phone_data_running.png")
        t0 = time.time()
        while True:
            st = json.load(urllib.request.urlopen(f"{BASE}/status"))
            if st["run"]["state"] == "idle" and st["last_run"] and st["last_run"]["finished"] >= t_start: break
            if time.time() - t0 > 900: raise TimeoutError("the run did not finish in 15 minutes")
            pg.drain(1)
        run = st["last_run"]
        print(f"upload run: ok={run['ok']} {run['seconds']} s, source {run['source']}, reason {run['reason']}")
        if not run["ok"]: fails.append("run failed: " + run["message"][-500:])
        pg.wait("!document.querySelector('#running') && document.body.dataset.view.startsWith('#/data') && document.querySelector('main').innerText.includes('Last run')", timeout=30)
        tr = Truth(live, day)
        # ---- 3: every screen at both sizes ----
        alert_ids = list(tr.alerts) + list(tr.slows)
        sensors = [(p, s["id"]) for p in "ABC" for s in tr.j["plants"][p]["sensors"]]
        screens = (["#/data", "#/today", "#/todo", "#/todo/A", "#/todo/B", "#/todo/C", "#/rooms/A", "#/rooms/B", "#/rooms/C", "#/rooms/nh3", "#/print"]
                   + [f"#/alert/{urllib.request.quote(i, safe='')}" for i in alert_ids]
                   + [f"#/rooms/{p}/{urllib.request.quote(s, safe='')}" for p, s in sensors])
        shoot = {"#/today", "#/todo", "#/rooms/A", "#/rooms/nh3", "#/data", "#/print",
                 "#/alert/" + urllib.request.quote("food_safety__Plant C__front_middle_cooler__2026-09-30__1400", safe=""),
                 "#/rooms/C/front_middle_cooler"}
        for size in ["phone", "desktop"]:
            pg.size(size)
            for h in screens:
                hh = f"{h}?d={day}"
                n_err = len(pg.errors)
                pg.view(BASE, hh)
                res = pg.js(COLLECT)
                tr.refresh()
                check_page(tr, res, f"{size} {h}", fails, counts)
                pages += 1
                if h in shoot: pg.shot(shots / f"{size}_{re.sub(r'[^a-z0-9]+', '_', h.lower()).strip('_')}.png")
                if h == "#/todo":
                    shown = {c["id"] for c in res["cards"]}
                    if shown != set(alert_ids): fails.append(f"{size} To do: cards {len(shown)} vs alerts {len(alert_ids)}: missing {set(alert_ids) - shown}")
                if h == "#/today":
                    want = {(p, s["id"]) for p in "ABC" for s in tr.j["plants"][p]["sensors"] if tr.roles[(p, s["id"])] == "cold_room" and (tr.fmax(p, s["id"], "hi") or 0) > 41}
                    got = {tuple(x["k"].split("|")[1:3]) for x in res["nums"] if x["k"].startswith("fmax|")}
                    if want != got: fails.append(f"{size} Today forecast list {sorted(got)} vs forecast table {sorted(want)}")
                if len(pg.errors) > n_err: fails += [f"{size} {h}: {e}" for e in pg.errors[n_err:]]
        # every alert of the day in the rule outputs is in the day file (and so on the To do screen)
        ev_day = tr.ev[tr.ev.start.dt.strftime("%Y-%m-%d") == day]
        ex_day = tr.extra[(tr.extra.date <= day) & (tr.extra.end_date >= day)]
        sl_day = tr.slow[(tr.slow.start <= day) & (tr.slow.end >= day)]
        if len(ev_day) + len(ex_day) != len(tr.alerts) or len(sl_day) != len(tr.slows):
            fails.append(f"alerts in the rule outputs {len(ev_day)}+{len(ex_day)}+{len(sl_day)} vs on screen {len(tr.alerts)}+{len(tr.slows)}")
        # ---- 4: acknowledgements ----
        pg.size("phone")
        aid = "food_safety__Plant C__front_middle_cooler__2026-09-30__1400"
        h = f"#/alert/{urllib.request.quote(aid, safe='')}?d={day}"
        pg.view(BASE, h)
        note = "Door found open, closed it. Product checked."
        pg.js(f"document.querySelector('#note').value = {json.dumps(note)}; document.querySelector('#who').value = 'Test run'")
        pg.js("document.querySelector('[data-act=on_it]').click()")
        pg.wait("(document.querySelector('#ackmsg')||{}).textContent === 'Saved.'")
        pg.call("Page.reload", ignoreCache=True)
        pg.wait(f"document.body.dataset.view === {json.dumps(h)}")
        st = pg.js("({pressed: document.querySelector('[data-act=on_it]').getAttribute('aria-pressed'), note: document.querySelector('#note').value, "
                   "chip: document.querySelector('.panel .state')?.textContent || ''})")
        saved = [x for x in json.loads(ack_file.read_text())["history"] if x["id"] == aid]
        print(f"after reload: on_it pressed={st['pressed']}, note kept={st['note'] == note}, chip={st['chip']!r}; in acknowledgements.json: {len(saved)}")
        if st["pressed"] != "true" or st["note"] != note or "I'm on it" not in st["chip"] or not saved or saved[-1]["action"] != "on_it":
            fails.append(f"acknowledgement not kept after reload: {st} {saved[-1:]}")
        tr.refresh(); check_page(tr, pg.js(COLLECT), "phone alert after reload", fails, counts)
        pg.js("document.querySelector('[data-act=fixed]').click()")
        pg.wait("(document.querySelector('#ackmsg')||{}).textContent === 'Saved.'")
        pg.view(BASE, f"#/todo?d={day}")
        res = pg.js(COLLECT); tr.refresh(); check_page(tr, res, "phone To do after Fixed", fails, counts)
        grp = next((c["group"] for c in res["cards"] if c["id"] == aid), "")
        print(f"after Fixed: the alert is under {grp!r}")
        if not grp.startswith("Done"): fails.append(f"Fixed alert not under Done: {grp!r}")
        pg.shot(shots / "phone_todo_after_fixed.png")
        # ---- 5: the night's alerts after the upload equal the ones before ----
        after = pd.read_csv(live / "nights" / day / "alerts.csv")
        if before is not None:
            same = before.equals(after)
            print(f"morning-package alerts for {day} before vs after the upload: identical {same} ({len(after)} rows)")
            if not same: fails.append("morning-package alerts changed after the upload")
    finally:
        if ack_backup is None: ack_file.unlink(missing_ok=True)
        else: ack_file.write_text(ack_backup)
        chrome.kill(); server.terminate()
        try: server.wait(5)
        except subprocess.TimeoutExpired: server.kill()
        shutil.rmtree(prof, ignore_errors=True)
    print(f"screens checked: {pages} (phone and desktop); tagged numbers checked: {counts['numbers']}; names: {counts['names']}; "
          f"constants: {counts['constants']}; charts: {counts['charts']}")
    print(f"screenshots: {shots}")
    if fails:
        print(f"FAILED: {len(fails)} problems")
        for f in fails[:80]: print("  " + f)
        sys.exit(1)
    print("PASSED: no console errors, no sideways scrolling, every number shown matches the sources")


if __name__ == "__main__":
    main()
