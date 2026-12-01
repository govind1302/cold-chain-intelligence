"""Phase 1: team plan rules read straight from operations records and report coverage (all known at the time).

  receipt_temp_out_of_spec  a temperature-controlled receipt whose product is out of spec at the door:
                            reefer setpoint 34F and product above 41F, or reefer setpoint -10F and product above 10F
                            -> Attention (a hold decision is needed for that load)
  dock_door_open_long       a dock door open more than 45 minutes -> Watch. The rooms the door serves
                            (asset_register.csv 'serves') are listed when they are monitored cold rooms or freezers.
  dock_door_repeated        a door with long openings on 4+ days within 14 days is ONE ongoing issue -> Watch;
                            its later long openings are standing items while they keep coming (gaps up to 14 days)
Grouping (so one problem is not paged many times):
  warm deliveries  one alert per plant, carrier and week (Mon-Sun), listing every out-of-spec receipt in it
  dock doors       one alert per door per day (the longest opening is the evidence)
  report_missing            a nightly report is absent ('missing from export' or 'controller reboot - no data')
                            -> data-health notice (not an alert: nothing is wrong in the plant, the data is missing)
Writes outputs/alerts_ops.csv and outputs/data_health_notices.csv.
"""
import pandas as pd

import config as cfg
from alert_utils import finish

DOOR_OPEN_MAX_MIN = 45
# asset_register.csv 'serves' -> monitored cold room / freezer points. Doors that serve only the dock, the back
# dock or a dock-area sensor ('UC-6 dock') list no room, so a door alert never points at a dock sensor.
DOOR_ROOMS = {("A", "D4"): ["uc_9_10_cooler"],                           # "UC-9/10 (adjacent)"
              ("B", "D1"): ["uf_1_ingr_freezer", "uf_2_ingr_freezer"],   # "UF-1/UF-2"
              ("B", "D2"): ["uf_1_ingr_freezer", "uf_2_ingr_freezer"],
              ("B", "D3"): ["uc_10_ingred_cooler", "uc_11_ingred_cooler"],  # "UC-10/UC-11"
              ("B", "D4"): ["uc_10_ingred_cooler", "uc_11_ingred_cooler"]}
MISSING_NOTES = ["missing from export", "controller reboot - no data"]
REPEAT_DAYS, REPEAT_WINDOW, REPEAT_GAP = 4, 14, 14   # 4+ door-days in 14 days = ongoing; ends after 14 quiet days


def receipts():
    rc = pd.read_csv(cfg.OPS / "receiving_log_2026-04_to_09.csv")
    bad = ((rc.reefer_setpoint_F == 34) & (rc.product_temp_at_receipt_F > 41)) | \
          ((rc.reefer_setpoint_F == -10) & (rc.product_temp_at_receipt_F > 10))
    x = rc[bad].copy()
    x["t"] = pd.to_datetime(x.arrived_at_door)
    x["week"] = x.t.dt.to_period("W-SUN")
    rows = []
    for (plant, carrier, week), g in x.groupby(["plant", "carrier", "week"]):
        g = g.sort_values("t")
        items = "; ".join(f"{r.receipt_id} {r.category} {r.product_temp_at_receipt_F:.1f}F (limit {41 if r.reefer_setpoint_F == 34 else 10}F, "
                          f"{r.reefer_setpoint_F:g}F reefer, door {r.door}, {r.disposition})" for r in g.itertuples())
        rows.append({"plant_code": plant[-1], "start": g.t.iloc[0], "end": g.t.iloc[-1], "level": "Attention",
                     "rule": "receipt_temp_out_of_spec", "points": ",".join([f"carrier_{carrier.split()[-1]}"] + [f"receipt_{i}" for i in g.receipt_id]),
                     "status": "new", "family": "operations", "title": "Delivery arrived out of temperature spec",
                     "detail": f"{carrier}: {len(g)} out-of-spec load{'s' if len(g) > 1 else ''} in the week of {week.start_time:%b %d}: {items}",
                     "what_to_check": "Hold the load and check product core temperatures before it is put away; record the decision. "
                                      "If it repeats, raise it with the carrier.",
                     "owner_role": "shift_supervisor", "peak_value": g.product_temp_at_receipt_F.max(), "n_items": len(g)})
    return rows


def doors():
    dk = pd.read_csv(cfg.OPS / "dock_door_events_2026-04_to_09.csv")
    dk = dk[dk.open_minutes > DOOR_OPEN_MAX_MIN].copy()
    dk["day"] = pd.to_datetime(dk.date)
    rows = []
    for (plant, door), g in dk.groupby(["plant", "door"]):
        p = plant[-1]
        rooms = DOOR_ROOMS.get((p, door), [])
        serves = f"; serves {', '.join(rooms)}" if rooms else ""
        days = sorted(g.day.unique())
        ongoing_from, last_day = None, None
        for d in days:
            gd = g[g.day == d].sort_values("open_minutes", ascending=False)
            r = gd.iloc[0]
            # Ongoing issue: 4+ door-days in the last 14 days (counting today).
            recent = sum(1 for x in days if d - pd.Timedelta(days=REPEAT_WINDOW - 1) <= x <= d)
            if ongoing_from is not None and (d - last_day).days > REPEAT_GAP:
                ongoing_from = None                                 # 14 quiet days: the issue is over
            status = "standing item" if ongoing_from is not None else "new"
            if ongoing_from is None and recent >= REPEAT_DAYS:
                ongoing_from = d
                ep_days = [d]
                for x in days:                                      # how long the ongoing issue lasts
                    if x > ep_days[-1] and (x - ep_days[-1]).days <= REPEAT_GAP: ep_days.append(x)
                n_ep = int(g[g.day.isin(ep_days)].shape[0])
                rows.append({"plant_code": p, "start": r.opened, "end": pd.Timestamp(ep_days[-1]) + pd.Timedelta(hours=23),
                             "level": "Watch", "rule": "dock_door_repeated", "points": ",".join([f"door_{door}"] + rooms),
                             "status": "new", "family": "operations", "title": "Dock door repeatedly open a long time",
                             "detail": f"Door {door} ({r.door_function}) was open more than {DOOR_OPEN_MAX_MIN} min on {recent} days in the last "
                                       f"{REPEAT_WINDOW} (today {r.open_minutes:.0f} min{', ' + r.carrier if isinstance(r.carrier, str) else ''}); "
                                       f"treated as one ongoing issue{serves}. It kept happening until {pd.Timestamp(ep_days[-1]):%b %d} "
                                       f"({len(ep_days)} days, {n_ep} openings)",
                             "what_to_check": "Inspect the door seal, leveler and how trailers dock at this door; check the room behind it.",
                             "owner_role": "maintenance_lead", "peak_value": recent, "n_items": n_ep})
                status = "standing item"
            last_day = d
            rows.append({"plant_code": p, "start": r.opened, "end": r.closed, "level": "Watch", "rule": "dock_door_open_long",
                         "points": ",".join([f"door_{door}"] + rooms), "status": status, "family": "operations",
                         "title": "Dock door open a long time",
                         "detail": f"Door {door} ({r.door_function}) open {r.open_minutes:.0f} min from {r.opened[-5:]}"
                                   + (f", {r.carrier} {r.direction.lower()}" if isinstance(r.carrier, str) else "")
                                   + (f"; {len(gd)} long openings today" if len(gd) > 1 else "") + serves,
                         "what_to_check": "Check the door seal and leveler, and the room behind the door for warming.",
                         "owner_role": "shift_supervisor", "peak_value": r.open_minutes, "n_items": len(gd)})
    return rows


def missing_reports():
    cov = pd.concat([pd.read_csv(cfg.CONTROLLER / f"Plant {p}" / f"Plant{p}_coverage.csv").assign(plant_code=p) for p in cfg.PLANTS])
    miss = cov[~cov.present & cov.note.isin(MISSING_NOTES)]
    return miss.assign(level="Notice", rule="report_missing", status="data health",
                       detail=lambda x: x.report + ": " + x.note)[["plant_code", "date", "report", "note", "level", "rule", "status", "detail"]]


if __name__ == "__main__":
    # n_items = how many records (receipts or door openings) each grouped alert stands for.
    a = finish(receipts() + doors(), extra=["n_items"])
    a.to_csv(cfg.OUT / "alerts_ops.csv", index=False)
    n = missing_reports()
    n.to_csv(cfg.OUT / "data_health_notices.csv", index=False)
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 160)
    items = a.groupby("rule").n_items.sum()
    print("records behind the alerts:", {"receipts out of spec": int(items.get("receipt_temp_out_of_spec", 0)),
                                         "long door openings": int(a[a.rule == "dock_door_open_long"].n_items.sum())},
          "| data-health notices (report_missing):", len(n))
    print("alerts after grouping (all / new):")
    print(a.groupby(["rule", "plant_code"]).agg(all=("status", "size"), new=("status", lambda s: int((s == "new").sum()))).unstack(fill_value=0).to_string())
    print("ongoing door issues:"); print(a[a.rule == "dock_door_repeated"][["plant_code", "date", "end_date", "detail"]].to_string(index=False))
    print(n.groupby(["plant_code", "note"]).size().to_string())
    # Checks against the team plan counts (records behind the grouped alerts).
    for name, got, want in [("receipt_temp_out_of_spec", int(items.get("receipt_temp_out_of_spec", 0)), 45),
                            ("dock_door_open_long", int(a[a.rule == "dock_door_open_long"].n_items.sum()), 83), ("report_missing", len(n), 43)]:
        print(f"check {name}: {got} records (team plan {want}) {'OK' if got == want else 'DIFFERENT'}")
