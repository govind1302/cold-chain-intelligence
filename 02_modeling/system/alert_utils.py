"""Small shared helpers for the rule modules added in Phase 1 (ammonia, setpoints, operations records).

Every one of these modules writes alerts in the same simple layout, so score.py and export_days.py can read them
the same way as the controller alerts:
  plant_code, start, end, date, end_date, level, rule, points, status, family, title, detail, what_to_check, owner_role
family says where the alert comes from:
  controller  rules on the controller readings (detect.py)
  setpoint    a room compared with its own setpoint (setpoints.py)
  ammonia     ammonia detector log and calibration table (ammonia.py)
  operations  facts read straight from operations records: receipts, dock doors (ops_rules.py)
"""
import pandas as pd

COLUMNS = ["plant_code", "start", "end", "date", "end_date", "level", "rule", "points", "status", "family",
           "title", "detail", "what_to_check", "owner_role", "peak_value"]


def day_episodes(days, gap_days=3):
    """Group sorted active days into episodes; a gap of more than gap_days days starts a new episode.
    Returns a list of (first_day, last_day, list_of_days)."""
    days = sorted(pd.to_datetime(pd.Series(list(days))).dt.normalize().unique())
    out, cur = [], []
    for d in days:
        if cur and (d - cur[-1]).days > gap_days:
            out.append((cur[0], cur[-1], cur)); cur = []
        cur.append(d)
    if cur: out.append((cur[0], cur[-1], cur))
    return out


def finish(rows, extra=()):
    """Turn a list of alert dicts into a DataFrame with the shared columns (dates as strings).
    extra: any additional columns a module wants to keep (for example n_items)."""
    a = pd.DataFrame(rows, columns=COLUMNS + list(extra))
    if a.empty: return a
    a["start"], a["end"] = pd.to_datetime(a["start"]), pd.to_datetime(a["end"])
    a["date"], a["end_date"] = a.start.dt.strftime("%Y-%m-%d"), a.end.dt.strftime("%Y-%m-%d")
    return a.sort_values(["plant_code", "start"]).reset_index(drop=True)
