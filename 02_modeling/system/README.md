# Cold Chain Intelligence: models (02_modeling/system)

> **Branch `models/v3.3-candidate`:** `expected.py` and `detect.py` carry the proposed v3.3 re-baseline fix and `score.py`
> adds strict scoring (see MODEL_CARD.md, "Candidate v3.3"). Not approved or frozen: `run_all.py` ends with a freeze
> warning, and `run_night.py` / `tools/run_sim.py` (without `--candidate`) refuse these rules until a version is approved.

## Quick start for teammates
1. **Install** (Python 3.13, from the repo root): `pip install -r requirements.txt`
2. **Rebuild everything** (from `02_modeling/system`, about 5 to 10 minutes): `python run_all.py`. It reads
   `data/cleaned_v2` (in the repo), writes `outputs/`, ends with the scorecard (`outputs/scorecard_current.csv`) and a
   check that the rules match frozen v3.2.
3. **Run one night**: `python run_night.py --date 2026-09-28 --init` the first time (builds the working data
   `outputs/live/` from the history before that date), then `python run_night.py --date 2026-09-29` for each next night
   (`--check` compares with the batch run). The raw exports are read from the client data folder (set `RAW_ROOT` if it
   is not in `~/Downloads/S2-CON-1-Odyssey - Cold Chain Intelligence Data`). Results: the morning package in
   `outputs/live/nights/<date>/` (`morning.md`, `alerts.csv`, `data_health.csv`, `forecast_next.csv`) and the
   consoles' data in `outputs/live/app/data/`.
4. **Start the console**: double-click `start_console.command` (on a Mac the first time: right-click it, then Open), or
   run `python server.py`. Then open http://127.0.0.1:8050 (floor console) and http://127.0.0.1:8050/analyst.html
   (analyst console). It needs step 3 once. `stop_console.command` stops it. The launcher uses Anaconda's Python, else
   `python3`; set `CCI_PYTHON` to use another.
5. **Client review check**: `review_check.py` reads the client's six review documents, which are not in the repo. Set
   `CCI_REVIEWS_DIR` to the client's "02 Daily Ammonia System Reviews" folder; without it the step prints a note and
   goes on.
6. **Blind test labels** stay outside the repo (`~/cci_blind_labels/`); pass them with `--labels` to the bench scorers.
   Never copy them into the repo.

Run everything with **`python run_all.py`** from this folder (about 5 to 10 minutes). Each step prints its checks.

| Step | Script | What it does | Main outputs |
|---|---|---|---|
| 1a | `data_prep.py` | One model-ready hourly table for all 3 plants: duplicates removed, broken readings and unreliable sensor-days excluded, outdoor temperature joined | `model_hourly.pkl` |
| 1b | `expected.py` | Expected value and band per sensor, hour and weekday/weekend: 4 versions compared | `step1_expected_value_comparison.csv` |
| 1c | `step1_finalize.py` | Picks rolling + weather, checks June 9 | `expected_final.pkl`, `step1_june9_check.png` |
| 2-4 | `detect.py` | Sudden faults, food safety, receiver, compressor trip, plant events, slow faults, context | `alerts_events.csv`, `alerts_slow.csv`, `sensor_fault_notices.csv` |
| 4a | `ammonia.py` | Ammonia rules A1-A7: readings vs 300/150/25 ppm, growing small leak, possible ammonia loss, calibration overdue, trip + ammonia | `alerts_ammonia.csv`, `detector_readings.csv` |
| 4b | `setpoints.py` | Plant A rooms vs their own setpoint, and every setpoint change | `alerts_setpoint.csv`, `setpoint_changes.csv` |
| 4c | `ops_rules.py` | Team plan rules: receipts out of spec, dock doors open > 45 min, missing reports | `alerts_ops.csv`, `data_health_notices.csv` |
| 6 | `score.py` | Scores alerts against the known events (answer key used only here); operations-record alerts counted separately; alerts per rule | `score_should_alert.csv`, `score_should_not.csv`, `score_false_alerts.csv`, `score_rule_counts.csv` |
| 4e | `compressor_health.py` | Plant B compressors against themselves at the same load, running hours only (v3.2) | `alerts_compressor.csv`, `compressor_health_daily.csv` |
| 5 | `forecast.py` | 24/48/72-hour forecast, P10/P50/P90, fair weather stand-in, method choice and conformal band from the last 14 days, explain misses | `forecast_comparison.csv`, `forecast_next.csv`, `forecast_misses.csv`, `forecast_hourly.pkl` |
| 7 | `export_days.py` | One file per morning for the console: alerts with evidence (every number checked against the data), slow faults, sensor bands, tomorrow's forecast, report coverage, data-health notices | `app/data/days.json`, `app/data/days/<date>.json` |
| 7a | `export_dashboard_feed.py` | The data file of the Cold Chain Monitor design prototype (claude.ai Design canvas): readings and operations records from `data/cleaned_v2`, plus the model's alerts (level and status), each sensor's verdict per day, its expected range per hour and the 72-hour forecast. Upload it to the canvas and point the screens' `fetch` at it | `dashboard_feed.json` (about 6 MB, not committed) |
| 7b | `review_check.py` | Real June vs the 6 client reviews: every reviewer item and every alert of ours, agreed / missed / extra; plant status | `outputs/reviews/review_check.csv`, `review_status.csv` |
| 7c | `review_writer.py` | Rebuilds the 6 reviews in the five-part format from our numbers only, every number footnoted to its source row (re-read and checked) | `outputs/reviews/review_<date>.md`, `side_by_side.html` |
| 8 | `scorecard.py` | Whole scorecard in one CSV; `python scorecard.py --compare v2_baseline current` prints two versions side by side | `scorecard_current.csv` (Phase 0 baseline: `scorecard_v2_baseline.csv`) |

| 4d | `short_excursions.py` | 15-minute dips and spikes from the daily summary: part of an existing alert, or information for the review (never a new alert) | `short_excursions.csv` |

`alert_utils.py` holds the shared alert layout used by the Phase 1 modules. `reviews/reviewer_items.csv` lists what each client
reviewer flagged (hand-encoded from the review documents; used only by `review_check.py`). Open `outputs/reviews/side_by_side.html`
in a browser to compare each client review with ours.

### Where the client review documents live (setting)
The six sample review documents (`Daily Ammonia System Review - 2026-06-xx (anonymized).docx`) are raw client files and are
not in the repo. `config.py` sets `REVIEWS_DIR`, by default
`~/Downloads/S2-CON-1-Odyssey - Cold Chain Intelligence Data/02 Daily Ammonia System Reviews`. To use another folder, set the
environment variable before running:
```bash
export CCI_REVIEWS_DIR="/path/to/02 Daily Ammonia System Reviews"
```
Every hourly rule needs 2 hours in a row. The one exception is a compressor trip with all load gone (1 hourly row, so a
75-minute power trip like E14 is still Critical); to require 2 hours there too, set `CCI_TRIP_MIN_HOURS=2`.

Only `review_check.py` reads the documents: it confirms all six are there and that the plant status lines in
`reviews/reviewer_items.csv` match each document. Everything else runs without them.

## Simulated test bench (Phase 2) and Phase 3 comparisons
```bash
python tools/simulate.py --run blind2 --blind --compressor-faults   # random seed; labels only in ~/cci_blind_labels/blind2_labels.csv
python tools/run_sim.py --run blind2 --out v3_2      # frozen v3.2, unchanged (--candidate / --extra for Phase 3 candidates)
python tools/score_sim.py --run blind2 --out v3_2 --labels ~/cci_blind_labels/blind2_labels.csv
python tools/bench_scorecard.py --compare v3_1_bench2 v3_2            # saved bench scorecards side by side
python tools/compare_real.py --name <model> --alerts <file>           # a candidate's extra alerts on the real replay
python tools/score_sim.py --run blind2 --out v3_2 --labels ... --with <file> --tag <model>   # the same on the bench
```
The forecast on a bench run (run_all.py runs it on the real data):
```bash
CCI_OUT_DIR=outputs/sim/open2/v3_2 CCI_CLEAN_DIR=outputs/sim/open2/data CCI_TEST_END=2027-04-14 python forecast.py
python tools/score_forecast_sim.py --run open2 --out v3_2       # bench skill and miss reasons against the injected faults
```
Open (non-blind) runs: `python tools/simulate.py --run open2 --seed 11 --compressor-faults` (labels in `outputs/sim/open2/labels.csv`).
`tools/cleaning_rules.py` (copy of the cleaning flags; `python tools/cleaning_rules.py` checks it against the real data).
`run_sim.py` refuses rule files that differ from the frozen fingerprints unless `--candidate` is given; it writes which
version ran to `models_version.txt`. Bench versions: open1/blind1 are bench v1 (Phase 2 record); open2/blind2 are bench v2
(compressor weather-term fix, compressor slow faults); see `outputs/sim/<run>/BENCH_VERSION.txt`.
A run's `data/` folder is about 340 MB: never commit `outputs/sim/` (regenerate a run from its seed: the seed is in the
manifest for open runs and in the labels file for blind runs). `freeze_check.py` compares the rule files with frozen v3.2.

## New data: intake and the one-night runner (Phase 5)
```bash
python intake.py --check-history                   # general zero-fill check on every real export (flags only PlantA_2026-09-15)
python intake.py --verify 2026-09-15 2026-09-30    # rebuild real nights from the raw files; must equal data/cleaned_v2
python run_night.py --date 2026-09-28 --init       # working data = the real history before 09-28, then that night
python run_night.py --date 2026-09-29 --check      # next night; --check compares its alerts with the batch replay
cd outputs/live/app && python -m http.server 8001  # the console on the working data
```
Raw exports are read from `RAW_ROOT` (default: the client data folder next to `REVIEWS_DIR`). The morning package is in
`outputs/live/nights/<date>/` (`morning.md`, `alerts.csv`, `data_health.csv`, `forecast_next.csv`, `intake_report.json`,
`manifest.json`). `CCI_LIVE_DIR` picks another working folder. `outputs/live*/` holds hundreds of MB of working CSVs: never
commit it (rebuild with `--init`).

## Floor console and local server (Phase 6)
Double-click `start_console.command` in Finder: it starts the server if needed and opens http://127.0.0.1:8050 (the server
keeps running in the background; `stop_console.command` stops it; its log is `outputs/live/server.log`). By hand:
```bash
python server.py                                       # http://127.0.0.1:8050 on the working data (outputs/live)
python tools/test_floor_console.py --date 2026-09-30   # end-to-end test in headless Chrome (uploads that night again)
```
The working data must exist first (once: `python run_night.py --date 2026-09-28 --init`). The server is local only
(127.0.0.1, no login) and serves the floor console (`app/index.html`, phone first: Today, To do, Alert, Rooms, Data and a
printable daily summary) and the analyst console (`/analyst.html`, the earlier console). Endpoints: `POST /upload` (a night's
raw export files; runs run_night.py), `GET /status` (per plant and report: received / missing / couldn't be read, and the
last run), `POST /rerun?date=` (the latest night only), `GET`/`POST /acks` (I'm on it / Fixed / False alarm, kept in
`outputs/live/acknowledgements.json`; no model reads them). It never passes `--init` and refuses a night earlier than the
latest one in the working data. Uploaded files are kept in `outputs/live/uploads/<date>/`; runs are logged in
`outputs/live/server_runs.json`. `outputs/live/` and `app/data/` are working files: never commit them.

## Batch consoles without the server (local, no Contextual needed)
```bash
cd app
python -m http.server 8000
```
Then open http://localhost:8000 (floor console, read only: saving updates and the Data screen need the server) or
http://localhost:8000/analyst.html (analyst console: Overview, Alerts, Plants, Daily review, Data health; June 9 is the best
demo). `app/data/` is generated by `export_days.py` (about 40 MB with the 72-hour forecast and floor fields), so it is not
committed.

Read `MODEL_CARD.md` for methods, parameters, results and limits. Never commit `outputs/*.pkl` (large working files).
