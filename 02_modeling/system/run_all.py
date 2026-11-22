"""Run every model step in order and stop at the first error. Usage: python run_all.py"""
import subprocess, sys, time

STEPS = ["data_prep.py", "expected.py", "step1_finalize.py", "detect.py", "score.py", "forecast.py"]
for s in STEPS:
    t = time.time()
    print(f"\n===== {s} =====", flush=True)
    r = subprocess.run([sys.executable, s])
    if r.returncode != 0:
        sys.exit(f"STOPPED: {s} failed")
    print(f"({s} took {time.time() - t:.0f}s)")
print("\nALL STEPS DONE. Results are in outputs/ (scorecard: score_*.csv, forecast_comparison.csv)")
