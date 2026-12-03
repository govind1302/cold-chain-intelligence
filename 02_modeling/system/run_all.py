"""Run every model step in order and stop at the first error. Usage: python run_all.py"""
import subprocess, sys, time

STEPS = ["data_prep.py", "expected.py", "step1_finalize.py", "detect.py",
         "ammonia.py", "setpoints.py", "ops_rules.py",          # Phase 1 rule modules (after detect: A7 uses its trips)
         "short_excursions.py",                                  # Phase 4b: 15-minute dips and spikes (information)
         "compressor_health.py",                                 # v3.2: compressor-aware slow faults (Phase 3 model 1)
         "score.py", "forecast.py", "export_days.py",            # forecast: 24/48/72 h P10-P90 (Phase 3 model 2)
         "export_dashboard_feed.py",                             # data file of the Cold Chain Monitor design prototype
         "review_check.py", "review_writer.py",                  # Phase 4: real-June check and the 6 rebuilt reviews
         "scorecard.py", "freeze_check.py"]                     # last: confirm the detection rules are still frozen
for s in STEPS:
    t = time.time()
    print(f"\n===== {s} =====", flush=True)
    r = subprocess.run([sys.executable, s])
    if r.returncode != 0:
        sys.exit(f"STOPPED: {s} failed")
    print(f"({s} took {time.time() - t:.0f}s)")
print("\nALL STEPS DONE. Results are in outputs/ (scorecard: score_*.csv, forecast_comparison.csv).")
print("Open the console: cd app && python -m http.server 8000, then visit http://localhost:8000")
