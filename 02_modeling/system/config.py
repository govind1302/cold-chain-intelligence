"""Shared settings for the Cold Chain Intelligence models.

Every number here is either from the client's materials or a documented
modeling choice that the evaluation step tests.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLEAN = ROOT / "data" / "cleaned_v2"
CONTROLLER = CLEAN / "Controller Data (cleaned)"
OPS = CLEAN / "05 Operations Context (cleaned)"
DOCS = CLEAN / "00 Cleaning Documentation"
OUT = Path(__file__).resolve().parent / "outputs"
OUT.mkdir(exist_ok=True)

PLANTS = ["A", "B", "C"]

# Learn on April-May, check on real June, test on July-September (team plan in the repo).
TRAIN = ("2026-04-01", "2026-05-31")
VALIDATE = ("2026-06-01", "2026-06-30")
TEST = ("2026-07-01", "2026-09-30")

# Points we model: every measured point except setpoints and transfer counters.
MODELED_UNITS = {"degF", "psig", "psid", "pct_level", "pct_FLA", "pct_open"}

# A sensor-day is unreliable if the sensor reported any broken reading that day (data-driven,
# no answer-key dates). Such days are never learned from and never raise a "real fault" alert.
SENSOR_FAULT_FLAGS = ("implausible_value", "stuck_value", "sensor_disconnected")

# Rolling baseline does not learn from anomalous hours (|z| > Z_CUT), so a fault cannot slowly
# become "normal". After this many rejected same-type days in a row it re-baselines (a real,
# lasting change such as a new setpoint).
REBASE_AFTER = 7

# Smallest spread allowed per unit, so a very steady sensor does not flag tiny wiggles.
# Same values as the Plant A baseline.
SPREAD_FLOOR = {"degF": 0.5, "psig": 2.0, "psid": 1.0, "pct_level": 2.0, "pct_FLA": 2.0, "pct_open": 2.0}

# Rolling baseline: how many past same-type days (weekday or weekend) to learn from.
ROLL_WEEKDAYS = 20   # about four weeks of weekdays
ROLL_WEEKENDS = 8    # about four weekends
ROLL_MIN = 5         # need at least this many past days before trusting the rolling value

# Outdoor temperature points in the controller data (used when weather records are missing, e.g. June).
CONTROLLER_AMBIENT = {"A": "ambient_temperature", "C": "ambient_air"}

# Anomaly cut-off (same as the Plant A baseline) and how many hours in a row it must last.
Z_CUT = 3.5
MIN_RUN = 2
