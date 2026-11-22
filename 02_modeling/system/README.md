# Cold Chain Intelligence: models (02_modeling/system)

Run everything with **`python run_all.py`** from this folder (about 5 to 10 minutes). Each step prints its checks.

| Step | Script | What it does | Main outputs |
|---|---|---|---|
| 1a | `data_prep.py` | One model-ready hourly table for all 3 plants: duplicates removed, broken readings and unreliable sensor-days excluded, outdoor temperature joined | `model_hourly.pkl` |
| 1b | `expected.py` | Expected value and band per sensor, hour and weekday/weekend: 4 versions compared | `step1_expected_value_comparison.csv` |
| 1c | `step1_finalize.py` | Picks rolling + weather, checks June 9 | `expected_final.pkl`, `step1_june9_check.png` |
| 2-4 | `detect.py` | Sudden faults, food safety, receiver, compressor trip, plant events, slow faults, context | `alerts_events.csv`, `alerts_slow.csv`, `sensor_fault_notices.csv` |
| 6 | `score.py` | Scores alerts against the 26 known events (answer key used only here) | `score_should_alert.csv`, `score_should_not.csv`, `score_false_alerts.csv` |
| 5 | `forecast.py` | Next-day forecast vs "copy yesterday" | `forecast_comparison.csv` |

Read `MODEL_CARD.md` for methods, parameters, results and limits. Never commit `outputs/*.pkl` (large working files).
