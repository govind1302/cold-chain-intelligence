"""Run the frozen detection steps, unchanged, on a simulated dataset.

  python tools/run_sim.py --run open1                              frozen rules -> outputs/sim/open1/outputs
  python tools/run_sim.py --run open1 --out v3_1 --candidate       rules that are not frozen yet -> outputs/sim/open1/v3_1
Reads outputs/sim/<run>/data and writes the chosen output folder, using only the data-location settings in config.py
(CCI_CLEAN_DIR, CCI_OUT_DIR, CCI_TEST_END). It checks first that the rule files match the frozen fingerprints, so a
bench result always belongs to a known version; --candidate allows a version that is not frozen yet (a proposed change
or a Phase 3 model) and records which files differ. models_version.txt in the output folder says which it was.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SYS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYS))
import freeze_check  # noqa: E402

STEPS = ["data_prep.py", "expected.py", "step1_finalize.py", "detect.py", "ammonia.py", "setpoints.py", "ops_rules.py", "short_excursions.py",
         "compressor_health.py"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", default="outputs")
    ap.add_argument("--candidate", action="store_true")
    ap.add_argument("--extra", nargs="*", default=[], help="model steps to run after the detection steps (Phase 3)")
    a = ap.parse_args()
    run = SYS / "outputs" / "sim" / a.run
    out = run / a.out
    man = json.loads((run / "manifest.json").read_text())
    changed = freeze_check.changed_files() if freeze_check.FROZEN.exists() else freeze_check.RULE_FILES
    if changed and not a.candidate: sys.exit(f"STOPPED: rule files differ from frozen models {freeze_check.VERSION}: {', '.join(changed)}")
    combined = hashlib.sha256("".join(freeze_check.fingerprints().sha256).encode()).hexdigest()[:16]
    out.mkdir(parents=True, exist_ok=True)
    (out / "models_version.txt").write_text(
        (f"frozen models {freeze_check.VERSION}" if not changed else f"candidate (differs from frozen {freeze_check.VERSION} in: {', '.join(changed)})")
        + f"\nrule files fingerprint {combined}\nextra steps: {' '.join(a.extra) or 'none'}\n")
    print(open(out / "models_version.txt").read().strip())
    env = dict(os.environ, CCI_CLEAN_DIR=str(run / "data"), CCI_OUT_DIR=str(out), CCI_TEST_END=man["test_end"])
    for s in STEPS + a.extra:
        t = time.time()
        r = subprocess.run([sys.executable, "-W", "ignore", s], cwd=SYS, env=env, capture_output=True, text=True)
        (out / "logs").mkdir(exist_ok=True)
        (out / "logs" / f"{Path(s).name}.log").write_text(r.stdout + r.stderr)
        print(f"{s}: {'ok' if r.returncode == 0 else 'FAILED'} ({time.time() - t:.0f}s)")
        if r.returncode != 0:
            print(r.stderr[-2000:]); sys.exit(f"STOPPED: {s} failed")


if __name__ == "__main__":
    main()
