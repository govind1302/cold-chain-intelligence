"""Models freeze: detection rules are frozen (see MODEL_CARD.md, "Frozen rule set").

  python freeze_check.py --freeze   record a SHA-256 fingerprint of every file that decides an alert
  python freeze_check.py            compare the files with the frozen fingerprints (run_all.py does this last)
A difference means a detection rule or setting changed. That needs the project lead's approval and a new version,
with its own scorecard next to outputs/scorecard_<version>_frozen.csv.
Versions (all frozen 2026-11-25): v3 (frozen/v3_fingerprints.csv); v3.1 (daily-peak rules sanitation-aware);
v3.2 (compressor health added; only the one-night peak rule is explained by sanitation, the 14-night trend notifies).
"""
import hashlib
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
VERSION = "v3.2"
FROZEN = HERE / "frozen" / f"{VERSION.replace('.', '_')}_fingerprints.csv"
# Every file whose code or settings can change which alerts are raised, or their level.
RULE_FILES = ["config.py", "data_prep.py", "expected.py", "step1_finalize.py", "detect.py", "ammonia.py",
              "setpoints.py", "ops_rules.py", "short_excursions.py", "alert_utils.py", "compressor_health.py"]


def fingerprints():
    return pd.DataFrame([{"file": f, "sha256": hashlib.sha256((HERE / f).read_bytes()).hexdigest()} for f in RULE_FILES])


def changed_files():
    now, then = fingerprints(), pd.read_csv(FROZEN)
    both = now.merge(then, on="file", how="outer", suffixes=("_now", "_frozen"))
    return list(both[both.sha256_now != both.sha256_frozen].file)


if __name__ == "__main__":
    if "--freeze" in sys.argv:
        FROZEN.parent.mkdir(exist_ok=True)
        fingerprints().to_csv(FROZEN, index=False)
        print(f"froze {len(RULE_FILES)} rule files as models {VERSION} into {FROZEN}")
        sys.exit(0)
    if not FROZEN.exists():
        print(f"no frozen fingerprints for models {VERSION} yet (run with --freeze)"); sys.exit(0)
    changed = changed_files()
    if not changed:
        print(f"detection rules match frozen models {VERSION} ({len(RULE_FILES)} files)")
    else:
        print(f"WARNING: detection rules differ from frozen models {VERSION} in:", ", ".join(changed),
              "- this needs approval and a new version number")
