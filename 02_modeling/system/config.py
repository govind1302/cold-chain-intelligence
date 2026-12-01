"""Shared settings for the Cold Chain Intelligence models.

Every number here is either from the client's materials or a documented
modeling choice that the evaluation step tests.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Data location settings (not rules). The simulated test bench (tools/) points the same, frozen detection code at a
# simulated dataset with these environment variables; without them everything uses the real cleaned data.
CLEAN = Path(os.environ.get("CCI_CLEAN_DIR", ROOT / "data" / "cleaned_v2"))
CONTROLLER = CLEAN / "Controller Data (cleaned)"
OPS = CLEAN / "05 Operations Context (cleaned)"
DOCS = ROOT / "data" / "cleaned_v2" / "00 Cleaning Documentation"
OUT = Path(os.environ.get("CCI_OUT_DIR", Path(__file__).resolve().parent / "outputs"))
OUT.mkdir(parents=True, exist_ok=True)

# The client's six sample "Daily Ammonia System Review" documents (.docx). They are raw client files, so they stay out
# of the repo. Default: the unzipped client data folder in Downloads. Override with the environment variable
# CCI_REVIEWS_DIR (for example: export CCI_REVIEWS_DIR="data/raw/02 Daily Ammonia System Reviews").
# Only review_check.py reads them, to confirm the documents are there and that reviews/reviewer_items.csv matches
# their plant status lines. No model uses them.
REVIEWS_DIR = Path(os.environ.get(
    "CCI_REVIEWS_DIR",
    Path.home() / "Downloads" / "S2-CON-1-Odyssey - Cold Chain Intelligence Data" / "02 Daily Ammonia System Reviews")).expanduser()

PLANTS = ["A", "B", "C"]

# Learn on April-May, check on real June, test on July-September (team plan in the repo).
TRAIN = ("2026-04-01", "2026-05-31")
VALIDATE = ("2026-06-01", "2026-06-30")
TEST = ("2026-07-01", os.environ.get("CCI_TEST_END", "2026-09-30"))   # the bench extends the last day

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
