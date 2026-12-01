"""Phase 6: the local server for the floor console. Local only (binds 127.0.0.1); no login.

  python server.py                                   http://127.0.0.1:8050 on the working data (outputs/live)
  python server.py --port 8060 --live outputs/live_0820

Endpoints
  GET  /                the floor console (app/index.html); /analyst.html is the analyst console
  GET  /data/...        the working data's day files (<live>/app/data, written by export_days.py in run_night.py)
  POST /upload          a night's raw controller exports (multipart field "files", optional field "date"). Each file is
                        checked by name (PlantA_2026-09-30_nightly-export.txt, or the June per-report names) and read with
                        the team's parser; files that cannot be read are set aside. The night's files are kept in
                        <live>/uploads/<date>/ and run_night.py runs for that date in the background.
  GET  /status          per plant and report: received / missing / couldn't be read, for the latest night (or ?date=),
                        with the files, the intake findings, the run in progress and the last finished run
  POST /rerun?date=D    run night D again from its stored files (the uploads, else the client data folder)
  GET  /acks            acknowledgements; POST /acks {id, action: on_it | fixed | false_alarm | clear, note, name, date}.
                        Kept in <live>/acknowledgements.json (every press is kept; the last one per alert counts).
                        Acknowledgements are not read by any model.
Rules: the server never passes --init, so the working data is only extended or its latest night replaced. A night earlier
than the latest one in the working data is refused: it would be judged with later nights already in the data. One run
at a time.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
from flask import Flask, jsonify, request, send_from_directory

import intake

HERE = Path(__file__).resolve().parent
FILE_RE = re.compile(r"^Plant([ABC])_(\d{4}-\d{2}-\d{2})_([A-Za-z0-9&\-]+)\.txt$")
NIGHTLY = "04 Extended History (Apr-May & Jul-Sep 2026)"     # PlantA_<date>_nightly-export.txt
PER_REPORT = "01 Raw Controller Exports"                      # June per-report files
ACTIONS = {"on_it": "I'm on it", "fixed": "Fixed", "false_alarm": "False alarm", "clear": "Cleared"}
MAX_FILE = 5 * 1024 * 1024

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024
LIVE = HERE / "outputs" / "live"
RUN = {"state": "idle"}
RUN_LOCK, ACK_LOCK = threading.Lock(), threading.Lock()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def write_json(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    os.replace(tmp, path)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def latest_night():
    """The last night in the working data (as run_night.py reads it)."""
    dates = []
    for p in "ABC":
        f = LIVE / "data" / "Controller Data (cleaned)" / f"Plant {p}" / f"Plant{p}_coverage.csv"
        if f.exists(): dates.append(pd.read_csv(f, usecols=["date"]).date.max())
    return max(dates) if dates else None


def night_dir(date):
    return LIVE / "uploads" / date


def layout(name):
    return NIGHTLY if name.endswith("_nightly-export.txt") else PER_REPORT


def tag(name):
    return intake.RAW_DIRS[layout(name)]


def stored_files(date):
    """The night's uploaded files (good ones), as (path, parser tag) like intake.raw_files."""
    return intake.raw_files(date, night_dir(date)) if night_dir(date).exists() else []


def source_for(date):
    """Where night D's files are read from: its uploads once anything was uploaded for it, else the client data folder."""
    if night_dir(date).exists(): return (night_dir(date) if stored_files(date) else None), "uploaded files"
    if intake.raw_files(date, intake.RAW_ROOT): return intake.RAW_ROOT, "client data folder"
    return None, None


def check_file(path, tag):
    """Read one export with the team's parser: points per report, value problems per report, unreadable lines."""
    try:
        blocks, issues = intake.parser()(str(path), tag)
    except Exception as e:                          # a file the parser cannot read at all
        return {"reports": {}, "value_problems": {}, "unread_lines": 0, "error": f"{type(e).__name__}: {e}"[:300]}
    reports, where = {}, {}
    for b in blocks:
        reports.setdefault(b["report"], set()).add(b["point"]); where[b["point"]] = b["report"]
    vp = {}
    for i in issues:
        if i[1] is not None: vp[where.get(i[1], "?")] = vp.get(where.get(i[1], "?"), 0) + 1
    return {"reports": {r: len(p) for r, p in sorted(reports.items())}, "value_problems": vp,
            "unread_lines": sum(1 for i in issues if i[1] is None), "error": None if blocks else "no report found in the file"}


_checked = {}


def checks(date):
    """Parser check of the night's files: uploaded ones (with the files set aside as unreadable) or the client folder."""
    root, source = source_for(date)
    rej = night_dir(date) / "unreadable"
    files = [(p, t) for p, t in (intake.raw_files(date, root) if root else [])]
    files += [(p, tag(p.name)) for p in sorted(rej.glob("*.txt"))] if rej.exists() else []
    key = (date, tuple((str(p), p.stat().st_mtime) for p, _ in files))
    if key not in _checked:
        out = []
        for p, t in files:
            m = FILE_RE.match(p.name)
            c = check_file(p, t)
            out.append({"name": p.name, "plant": m[1] if m else "?", "bytes": p.stat().st_size, "set_aside": p.parent.name == "unreadable", **c})
        _checked[key] = out
    return _checked[key], source


def night_status(date):
    files, source = checks(date)
    rep = read_json(LIVE / "nights" / date / "intake_report.json", None)
    plants = {}
    for plant, reports in intake.EXPECTED_REPORTS.items():
        p = plant[-1]
        mine = [f for f in files if f["plant"] == p]
        rows = []
        for r in reports:
            got = [f for f in mine if r in f["reports"]]
            if got:
                bad = sum(f["value_problems"].get(r, 0) for f in got)
                rows.append({"report": r, "state": "received", "points": sum(f["reports"][r] for f in got),
                             "note": f"{bad} points had values that could not be read" if bad else ""})
            elif any(f["error"] or f["unread_lines"] for f in mine):
                rows.append({"report": r, "state": "unreadable", "points": 0,
                             "note": next((f["error"] for f in mine if f["error"]), "") or "the file has lines the parser could not read"})
            else:
                rows.append({"report": r, "state": "missing", "points": 0, "note": "no file for this plant" if not mine else "not in the file"})
        notes = []
        if rep:
            notes += [f"hours {z['hours']} read 0.0 (export cut short); ignored" for z in rep.get("zero_filled", []) if z["file"].startswith(f"Plant{p}")]
            notes += [f"new point {x.split(': ', 1)[1]}" for x in rep.get("new_points", []) if x.startswith(plant)]
            notes += [f"usual point missing: {x.split(': ', 1)[1]}" for x in rep.get("usual_points_missing", []) if x.startswith(plant)]
        plants[p] = {"reports": rows, "files": [{k: f[k] for k in ("name", "bytes", "set_aside", "error")} for f in mine], "notes": notes}
    man = LIVE / "nights" / date / "manifest.json"
    package = None
    if man.exists():
        mj = read_json(man, {})
        package = {"written": datetime.fromtimestamp(man.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                   "notifying_alerts": mj.get("notifying_alerts_today"), "models": mj.get("models"),
                   "rows": rep.get("rows") if rep else None}
    return {"date": date, "source": source, "plants": plants, "package": package}


def history():
    return read_json(LIVE / "server_runs.json", [])


def run_night(date, root, source, reason):
    """Run run_night.py for one night in the background (never with --init)."""
    cmd = [sys.executable, "-W", "ignore", str(HERE / "run_night.py"), "--date", date, "--raw-root", str(root)]
    assert "--init" not in cmd
    env = dict(os.environ, CCI_LIVE_DIR=str(LIVE))
    t0 = time.time()
    RUN.update(state="running", date=date, started=now(), source=source, reason=reason)
    try:
        r = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True, timeout=1800)
        ok, out = r.returncode == 0, (r.stdout + r.stderr).strip()
    except Exception as e:
        ok, out = False, f"{type(e).__name__}: {e}"
    entry = {"date": date, "source": source, "reason": reason, "started": RUN["started"], "finished": now(),
             "seconds": round(time.time() - t0), "ok": ok, "message": out[-1500:]}
    write_json(LIVE / "server_runs.json", history() + [entry])
    _checked.clear()
    RUN.clear(); RUN.update(state="idle")


def start_run(date, reason):
    """Start a run if the date is allowed and nothing else runs. Returns (status code, body)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
        return 400, {"error": "date must look like 2026-09-30"}
    last = latest_night()
    if last is None:
        return 409, {"error": "no working data yet: set it up once with run_night.py --init (see README)"}
    if date < last:
        return 409, {"error": f"the working data already runs to {last}; {date} would be judged with later nights in the data. "
                              f"Only {last} or a later night can be run here."}
    root, source = source_for(date)
    if root is None:
        return 404, {"error": f"none of the files for {date} could be read" if source else f"no files for {date}: upload them first"}
    with RUN_LOCK:
        if RUN["state"] == "running":
            return 409, {"error": f"a run for {RUN['date']} is in progress; try again when it ends"}
        RUN.update(state="running", date=date, started=now(), source=source, reason=reason)
    threading.Thread(target=run_night, args=(date, root, source, reason), daemon=True).start()
    gap = (pd.Timestamp(date) - pd.Timestamp(last)).days - 1
    return 202, {"started": date, "source": source, "warning": f"{gap} night(s) before it have no data" if gap > 0 else ""}


@app.get("/")
def console():
    return send_from_directory(HERE / "app", "index.html", max_age=0)


@app.get("/analyst.html")
def analyst():
    return send_from_directory(HERE / "app", "analyst.html", max_age=0)


@app.get("/data/<path:p>")
def data(p):
    return send_from_directory(LIVE / "app" / "data", p, max_age=0)


@app.get("/status")
def status():
    last = latest_night()
    date = request.args.get("date") or (RUN.get("date") if RUN["state"] == "running" else None) or last
    if date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return jsonify({"error": "date must look like 2026-09-30"}), 400
    nights = sorted(x.name for x in (LIVE / "nights").glob("20*")) if (LIVE / "nights").exists() else []
    runs = history()
    last_run = runs[-1] if runs else None
    if last and (LIVE / "nights" / last / "manifest.json").exists():
        t = datetime.fromtimestamp((LIVE / "nights" / last / "manifest.json").stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        if not last_run or t > last_run["finished"]:
            last_run = {"date": last, "source": "command line", "finished": t, "ok": True, "seconds": None, "message": ""}
    return jsonify({"server": True, "live": str(LIVE), "latest_night": last, "nights": nights, "run": dict(RUN),
                    "last_run": last_run, "night": night_status(date) if date else None, "server_time": now()})


@app.post("/upload")
def upload():
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "choose the night's export files first"}), 400
    names = [os.path.basename(f.filename or "") for f in files]
    wrong = [n for n in names if not FILE_RE.match(n)]
    if wrong:
        return jsonify({"error": "not a controller export name (PlantA_2026-09-30_nightly-export.txt): " + ", ".join(wrong)}), 400
    dates = {FILE_RE.match(n)[2] for n in names}
    date = request.form.get("date") or (dates.pop() if len(dates) == 1 else "")
    if not date or any(FILE_RE.match(n)[2] != date for n in names):
        return jsonify({"error": "all files must be for the same night" + (f" ({date})" if date else "")}), 400
    if RUN["state"] == "running":
        return jsonify({"error": f"a run for {RUN['date']} is in progress; try again when it ends"}), 409
    last = latest_night()
    if last and date < last:
        return jsonify({"error": f"the working data already runs to {last}; {date} is earlier and cannot be added"}), 409
    d = night_dir(date)
    for f, n in zip(files, names):
        body = f.read(MAX_FILE + 1)
        if len(body) > MAX_FILE:
            return jsonify({"error": f"{n} is larger than 5 MB"}), 400
        dst = d / layout(n) / f"Plant {FILE_RE.match(n)[1]}" / n
        dst.parent.mkdir(parents=True, exist_ok=True)
        (d / "unreadable" / n).unlink(missing_ok=True)
        dst.write_bytes(body)
        c = check_file(dst, tag(n))
        if c["error"]:                              # set aside: the run goes ahead with the other files
            (d / "unreadable").mkdir(exist_ok=True)
            shutil.move(str(dst), d / "unreadable" / n)
    _checked.clear()
    code, body = start_run(date, "upload")
    body["files"] = names
    return jsonify(body), code


@app.post("/rerun")
def rerun():
    code, body = start_run(request.args.get("date", ""), "re-run")
    return jsonify(body), code


@app.get("/acks")
def acks():
    h = read_json(LIVE / "acknowledgements.json", {"history": []})["history"]
    cur = {}
    for x in h:
        if x["action"] == "clear": cur.pop(x["id"], None)
        else: cur[x["id"]] = x
    return jsonify({"items": cur, "presses": len(h)})


@app.post("/acks")
def ack():
    x = request.get_json(silent=True) or {}
    if not isinstance(x.get("id"), str) or not x["id"] or len(x["id"]) > 300 or x.get("action") not in ACTIONS:
        return jsonify({"error": "need an alert id and an action (on_it, fixed, false_alarm or clear)"}), 400
    entry = {"id": x["id"], "action": x["action"], "label": ACTIONS[x["action"]], "note": str(x.get("note") or "")[:500],
             "name": str(x.get("name") or "")[:60], "date": str(x.get("date") or "")[:10], "at": now()}
    with ACK_LOCK:
        f = LIVE / "acknowledgements.json"
        data = read_json(f, {"history": []})
        data["history"].append(entry)
        write_json(f, data)
    return jsonify(entry), 201


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--live", default=str(LIVE), help="working folder (made once with run_night.py --init)")
    a = ap.parse_args()
    LIVE = Path(a.live).resolve()
    if not (LIVE / "data").exists():
        sys.exit(f"no working data in {LIVE}: set it up once with  python run_night.py --date 2026-09-28 --init")
    print(f"floor console on http://{a.host}:{a.port}  (working data {LIVE}; latest night {latest_night()})")
    app.run(host=a.host, port=a.port, threaded=True, debug=False)
