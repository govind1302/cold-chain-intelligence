# Model card: Cold Chain Intelligence detection and forecast

## Purpose
Each night, find real refrigeration and food-safety problems early at Plants A, B and C, stay quiet on
broken sensors, data gaps and normal operation, and forecast tomorrow. Built to the client's kickoff deck:
"start simple (rolling median and spread per hour), then earn the complexity", alert levels Watch /
Attention / Critical, catch June 9 the same day and the 2:45 am trend by day 2.

## Data and honest testing
- 113 sensors (setpoints and counters excluded), hourly, April-September 2026. June is real; other months are simulated.
- Learn on April-May, check on real June, test on July-September. Each day uses only past data.
- No answer-key dates are used by the models. A sensor-day with any broken reading (implausible, stuck,
  disconnected) is unreliable: never learned from, never a "real fault" alert. The 26 known events are used only in `score.py`.
- Inputs known at the time (Phase 1): the ammonia detector log and calibration table (real sensor data), Plant A setpoints
  read from each hour's data, the receiving log, dock door events, and report coverage. Work orders, alarm history,
  shift log and field rounds are never inputs.

## Methods and parameters
| Part | Method | Parameters |
|---|---|---|
| Expected value | Rolling median and MAD per sensor x hour x weekday/weekend, + Huber weather adjustment for 30 weather-sensitive sensors | previous 20 weekdays / 8 weekend days; min 5; spread floor 0.5F, 2 psig, 2%; weather kept if corr >= 0.3 |
| Do not learn faults | Rolling baseline skips anomalous hours; re-baselines after 7 days of a lasting change | compressors exempt (lead/lag) |
| Sudden fault | Robust z beyond band, big enough and long enough | z > 3.5; size: cold rooms 2F, freezers/rooms 5F, engine 8F, 10 psig, 8% level; 2h (cold rooms, system) or 3h |
| Food safety | Cold room above 41F | 2+ hours in a row (hourly data cannot see 30 min) -> Attention |
| Receiver | Plant A receiver level | <= 1% for 2+ hours, 6am-10pm -> Critical |
| Compressor trip, no backup | Plant B motor loads | a running machine stops and all load is gone, or load is 40%+ down for 2 hours -> Critical. The "all load gone" path is the one rule allowed 1 hourly row (`TRIP_MIN_HOURS`, env `CCI_TRIP_MIN_HOURS`): E14's power trip shows load 0 only in the 15:00 row |
| Plant event | 3+ sensors beyond band in the same hours, for 2+ hours in a row = one event (Phase 4c: was 1 hour) | Attention if 2+ cold rooms above 41F, or 3+ cold rooms beyond band, in each of 2+ hours in a row (client: "many rooms at once"; Phase 4c: the 41F path was 1 hour) |
| Ammonia A1-A3 (`ammonia.py`) | Each detector reading vs IDLH and the detector's own setpoints | >= 300 ppm Critical (evacuate); >= 150 ppm alarm Critical; >= 25 ppm warning Attention |
| Ammonia A4 growing small leak | Detections per detector | >= 3 in the last 14 days and more than in the 30 days before -> Watch; not judged when the 44-day look-back touches June (no detector log for June) |
| Ammonia A5 possible loss | A4 at a plant + its receiver drifting down | receiver: mean of last 14 daily means below the April-May 5th percentile (28.3%) and Theil-Sen slope < 0 -> Attention. Plant A only (only HPR V1 is identified as a receiver) |
| Ammonia A6 calibration overdue | Calibration table | on/after the due date with no newer calibration -> Attention (maintenance); that detector's readings marked "less trusted" |
| Ammonia A7 trip + ammonia | detect.py compressor trips + detector log | a detector reading at the same plant within 2 hours of a trip -> Critical "leak suspected" |
| Ongoing ammonia episodes | A4/A5 switch off and on while a leak grows steadily | a new episode within 14 days of the last one on the same detector is a standing item |
| Ammonia "getting worse" | Detection rate while an A4 issue is open | 14-day count at least double, and 3+ more than, the count at the last notification -> re-notify; A4 raised to Attention, A5 re-notified at Attention (not Critical: readings stay below the 25 ppm warning) |
| Setpoint offset (`setpoints.py`) | Plant A cold rooms and freezers vs that hour's setpoint | daily mean >= 5F above setpoint on 2+ days in a row -> Watch; gaps counted in days with data (a missing export is not a recovery); Plants B/C keep learned normal only |
| Setpoint offset, Plant B (Phase 4b) | Plant B cold rooms and freezers vs that hour's setpoint, only from 2026-06-10 (the first export with real Plant B setpoints) | same 5F / 2 data-days rule; setpoint found through the point inventory (Plant B names are cut short); spirals left out (production-cycled) |
| Setpoint change log | Every change of each Plant A and Plant B setpoint | `setpoint_changes.csv`: last hour before, first hour after, old, new (Plant A 4, Plant B 12) |
| Production-cycled equipment (Phase 4b) | Points whose temperature follows the production schedule are judged only in their steady state | spirals SF-1/SF-2: while production runs; Plant C blast freezer: while production is off (idle about -8F, std 1.3F; during production +6F mean, std 12.8F from batch loading). Applies to the sudden rule and drift (at least 6 judged hours a day); daily-peak rules skip them. Months without a schedule (June) are not judged |
| Short 15-minute readings (Phase 4b, `short_excursions.py`) | Daily-summary 15-min lows/highs of pressures and levels beyond the hour's band (z > 3.5, 10 psig / 5 psid / 8%), and cold-room 15-min highs above 41F | never a new alert (one 15-min value cannot show 2 hours, or the client's 30 minutes): "part of an alert" if an alert covers it, otherwise information in the daily review |
| Team plan rules (`ops_rules.py`) | Receiving log, dock doors, report coverage | receipt out of spec (34F reefer & product > 41F, or -10F reefer & product > 10F) -> Attention; door open > 45 min -> Watch (lists the cold room the door serves, from the asset register); report missing -> data-health notice, not an alert |
| Grouping repeats (operations) | One problem, one notification | warm deliveries: one alert per plant, carrier and week; dock doors: one alert per door per day; a door long-open on 4+ days within 14 is one ongoing issue (later openings are standing items until 14 quiet days) |
| Slow faults | Daily 15-min peak vs rolling normal; peak trend (Theil-Sen, 14 days); drift (EWMA 0.3 of daily z vs April-May) | z > 3.5; slope >= 0.5F/day and above April-May p95; EWMA > 2.5 for 2 days |
| Review writer (Phase 4b) | Equipment status and short readings as information, not alerts | Plant B: hours each compressor ran (load > 5% FLA), average and 15-min high load, discharge temperature and pressure highs, lead machine per stage (asset register: C01/C02 high stage, C03 booster B-1, C04 booster B-2 standby), hand-overs between hourly rows, spiral pull-down hours; Plant A: discharge pressure and receiver |
| Standing items (Phase 4c) | A sensor that alerted on 5 of the previous 7 days WITH DATA for it (was: calendar days) is listed, not paged | re-notified as "getting worse" when, against the worst day of the same rule in those 7 data days, the hours beyond the limit or the peak (F above 41 for food safety, z otherwise) at least double and rise by 3 or more; needs a same-rule day to compare with; once per sensor, rule and day |
| Context | Standing items, sanitation windows, temperature-controlled deliveries, planned controller work, spiral running schedule, docks as context | standing: 5 of previous 7 days; delivery within 3h before; food-safety alerts never explained away |
| Forecast | 24/48/72 h P10/P50/P90 (quantile gradient boosting) on the last day, last week, the rolling normal as of the issue day, schedule, a fair weather stand-in; method choice and conformal band from the last 14 days | trained April-May |

## Frozen rule set: models v3.2 (v3, v3.1 and v3.2 all frozen 2026-11-25)
Detection rules are frozen. `freeze_check.py` keeps a SHA-256 fingerprint of the 11 files that decide alerts
(`frozen/v3_2_fingerprints.csv`: config, data_prep, expected, step1_finalize, detect, ammonia, setpoints, ops_rules,
short_excursions, alert_utils, compressor_health; v3 and v3.1 kept in `frozen/`) and `run_all.py` checks it at the end of
every run. Scorecards at each freeze: `outputs/scorecard_v3_frozen.csv`, `scorecard_v3_1_frozen.csv` (identical to v3),
`scorecard_v3_2_frozen.csv`; bench: `bench_v3_scorecard.csv`, `bench_v3_1_scorecard.csv` (bench v1),
`bench_v3_2_scorecard.csv` (bench v2). Any change to a rule or setting needs the project lead's approval and a new
version number. Reporting code (score, scorecard, export_days, review_check, review_writer, the console), the forecast and
the test bench are not frozen. The table is v3; the v3.1 and v3.2 changes are marked.

| Area | Setting | v3 value |
|---|---|---|
| Data | modeled points | units degF, psig, psid, pct_level, pct_FLA, pct_open; setpoints and transfer counters excluded (113 sensors) |
| Data | unreliable sensor-day | any implausible_value, stuck_value or sensor_disconnected reading that day: never learned from, never alerted |
| Data | splits | learn 2026-04-01..05-31, check 06-01..06-30 (real), test 07-01..09-30 |
| Data | outdoor temperature | weather service, else controller ambient (Plant A ambient_temperature, Plant C ambient_air) |
| Data location (not rules) | env settings | `CCI_CLEAN_DIR`, `CCI_OUT_DIR`, `CCI_TEST_END` (defaults: real cleaned data, outputs/, 2026-09-30); `CCI_REVIEWS_DIR` for the review documents |
| Expected value | rolling median and MAD | per sensor x hour x weekday/weekend; previous 20 weekdays / 8 weekend days; at least 5 days |
| Expected value | spread floor | 0.5F, 2 psig, 1 psid, 2% level, 2% FLA, 2% open |
| Expected value | weather adjustment | Huber regression on outdoor temperature, kept where abs(corr) >= 0.3 in April-May |
| Expected value | do not learn faults | skip hours with abs(z) > 3.5; re-baseline after 7 rejected days in a row; compressors exempt |
| Roles | cold rooms (41F rule) | A: UC-3/4, UC-5..8, UC-9/10, UC-11/12, UC-13/14, UC-15/16, UC-17/18, UC-19/20, UC-21/22, UC-23/24, UC-25, UC-26; B: UC-8, UC-9, UC-10, UC-11; C: Bulk Coolers 1-2, Front Left, Front Middle, Queso Cup Chiller |
| Roles | freezers | names starting uf_, sf_, freezer, blast; engine rooms: names with engine_room; context (never alerted): ambient, HVAC-1, dock and hallway points; compressors: names ending _c01.._c04 |
| Roles | production-cycled | SF-1, SF-2 judged while production runs; Plant C blast freezer while production is off; not judged in months with no schedule; drift needs 6 judged hours a day; daily-peak rules skip them |
| Sudden | beyond band | z > 3.5 (warm side only for rooms and freezers; both sides for system points) |
| Sudden | big enough | cold rooms 2F, freezers 5F, engine rooms 8F, other rooms 5F, 10 psig, 5 psid, 8% level, 15% open |
| Sudden | long enough | 2 h cold rooms and system points, 3 h freezers, engine rooms and other rooms; level Watch; engine room peak >= 95F -> Attention |
| Food safety | cold room above 41F | 2+ hours in a row -> Attention (the client's 30 minutes cannot be measured hourly) |
| Receiver | Plant A HPR V1 | <= 1% for 2+ hours between 06:00 and 21:59 -> Critical |
| Compressor trip | Plant B motor loads | a machine at >= 20% FLA drops to <= 5% and either total load falls to <= 10% of the hour before (1 hourly row allowed: `TRIP_MIN_HOURS` = 1) or stays <= 60% for 2 hours -> Critical |
| Plant event | several sensors | 3+ sensors beyond band in the same hours for 2+ hours in a row -> Watch; Attention if 2+ cold rooms above 41F, or 3+ cold rooms beyond band, in each of 2+ hours in a row |
| Slow faults | peak rising | recurring daily 15-min peak (same time on 50%+ of April-May days) with z > 3.5 against the median and MAD of the last 28 normal peaks (at least 10) -> Watch; abnormal peaks are not learned |
| Slow faults | peak trend | Theil-Sen slope of the last 14 daily peaks >= 0.5F/day and the peak above its April-May 95th percentile -> Watch |
| Slow faults | drift | EWMA (alpha 0.3) of the daily mean z against the April-May weather-adjusted normal > 2.5 on 2 days in a row (warm side for rooms; both sides for system points) -> Watch |
| Slow faults | episodes | daily alerts on the same sensor and rule merge when at most 3 days apart (v3.1: and the same status) |
| Slow faults | **v3.1, v3.2** sanitation | a washdown room's one-night peak_rising alert whose 15-min peak time falls in a scheduled sanitation window (the hourly rules' windows: from 1 hour before the start to the end) is "explained: sanitation window" and does not notify; v3.1 also explained peak_trend, v3.2 lets the 14-night trend notify; learning unchanged |
| **v3.2** Compressor health | Plant B C-01..C-03, running hours only (load > 5% FLA this hour and the hour before) | Huber regression of motor load, oil pump pressure, oil filter differential, oil temperature, oil separator temperature on the machine's own slide valve, suction and discharge pressure (April-May running hours); daily mean residual (6+ running hours); EWMA 0.3 over running days of z (April-May median and MAD) beyond 3.5 in the failure direction and at least 2% FLA / 5 psi / 1 psid / 2F, on 2 running days in a row -> Watch (comp_health); episodes merge across 7 days, a new one within 14 days is standing; real June and C-04 not judged |
| Standing items | ongoing issue | a sensor that alerted on 5 of its previous 7 days with data is listed, not paged (Critical alerts never become standing) |
| Standing items | getting worse | against the worst same-rule day in those 7 data days: hours, or peak (F above 41 for food safety, z otherwise), at least double and rise by 3 or more -> re-notified once per sensor, rule and day |
| Context | explanations | sanitation window (washdown rooms only, not Critical); temperature-controlled delivery from 3 h before to 1 h after the start (Watch freezer/cold-room events only); planned controller or firmware work orders (not Critical); food-safety alerts are never explained away |
| Ammonia | A1 / A2 / A3 | reading >= 300 ppm Critical; >= the detector's alarm setpoint (150) Critical; >= its warning setpoint (25) Attention |
| Ammonia | A4 growing leak | >= 3 detections in the last 14 days and more than in the 30 days before -> Watch; not judged when the 44-day look-back touches a month with no detector log |
| Ammonia | A5 possible loss | A4 plus the Plant A receiver's last-14-day mean below its April-May 5th percentile and falling (Theil-Sen slope < 0, at least 7 days) -> Attention |
| Ammonia | A6 / A7 | calibration due date passed with no newer calibration -> Attention, readings less trusted; compressor trip and a detector reading within 2 hours -> Critical |
| Ammonia | repeats | a new A4/A5 episode within 14 days of the last on the same detector is standing; "getting worse" when the 14-day count doubles and rises by 3+ (A4 -> Attention; A5 stays Attention) |
| Setpoints | offset | Plant A every day, Plant B from 2026-06-10: cold room or freezer day mean >= 5F above that day's setpoint on 2 data days in a row -> Watch; episode gaps counted in days with data (7); a new episode within 14 data days is standing; spirals excluded |
| Operations | receipts | 34F reefer and product > 41F, or -10F reefer and product > 10F -> Attention; one alert per plant, carrier and week |
| Operations | dock doors | open > 45 min -> Watch, one per door per day; 4+ door-days within 14 = one ongoing issue until 14 quiet days |
| Operations | missing reports | "missing from export" or "controller reboot - no data" -> data-health notice, not an alert |
| Short readings | 15-min highs and lows | system points beyond the hour's band (z > 3.5 and the sudden size limits) and cold rooms above 41F: never an alert; "part of an alert" or information in the review |
| Levels | client deck | Watch / Attention / Critical; "Healthy" when nothing notifies |
| Forecast (not detection) | 24 / 48 / 72 h | see Phase 3 model 2 (forecast.py); replaced the next-day forecast on 2026-11-25 |

## Results (from `score.py` and `forecast.py`; full list in `outputs/scorecard_current.csv`)
Phase 0 baseline saved as `outputs/scorecard_v2_baseline.csv`. Compare with `python scorecard.py --compare v2_baseline current`.

| Check | v2 baseline | Now (Phases 1, 4, 4b, 4c) | Target |
|---|---|---|---|
| Real events caught | 14 of 16 (E16, E18 missed, both "weak") | 15 of 17 (E20 added and caught; E16, E18 still missed); v3.2: 17 of 17 | 80%+ |
| June 9 (E01) | Critical, same day | Critical, same day | same day |
| 2:45 am freezer trend (E03) | first alert June 1 | first alert June 1 | by day 2 |
| E10 possible ammonia loss | Watch, 35 days after start (09-05) | Attention, 18 days after start (08-19, rule A5); "getting worse" on 09-09 | earlier |
| E20 detector calibration overdue | not scored | Attention on 08-29, the due date (rule A6) | same day |
| Should-not-alert cases (sensor faults, gaps, planned work, lead/lag) | 0 wrong alerts in all 8 | 0 wrong alerts in all 8 | 0 |
| False alerts per plant per week, July-September (detections) | A 1.6, B 1.8, C 1.5 | A 1.4, B 0.3, C 1.2 (4b: A 1.6, B 1.1, C 1.4; 4c: one-hour plant events gone) | <= 2 |
| False alerts on real June (detections, answer key) | 31 (A 7, B 12, C 12) | 24 (A 8, B 10, C 6) (4b: 27) | lower is better |
| Operations exceptions per week, July-September (grouped; never counted as false) | - | A 1.5, B 3.3, C 0.8 (before grouping: A 3.1, B 4.0, C 0.8) | client to confirm |
| Total alerts per week, July-September (everything that notifies) | - | A 4.6, B 4.0, C 2.3 (4b: A 5.2, B 4.9, C 2.5) | client to confirm |
| Real June vs the 6 client reviews: reviewer items we also show | - | 76 of 98 (50 with an alert, 16 as a standing item or notice, 10 as information in the review); 22 missed. 4b: 78; Phase 4: 73 | higher is better |
| Real June: our notifying alerts on review days the reviewer also flagged | - | 34 of 36 (2 extra). 4b: 35 of 37; Phase 4: 35 of 43 | higher is better |
| Real June: plant status same as the reviewer | - | 7 of 18 (4 more are correct by the client's definition; see the status table) | - |
| Rebuilt reviews: numbers traced to a source row | - | 1,006 references, all re-read and matching; 257 of 274 reviewer numbers equal ours (+5 the reviewer quoted from readings our cleaning rejects) | all |
| Next-day forecast vs "copy yesterday" | 35% better (July-September), 16% better (real June) | replaced (Phase 3): 24/48/72 h forecast 39-54% better than copying the last day, 16-21% better than the rolling normal on Jul-Sep; P10-P90 coverage 81-82% (real June 53-55%) | >= 15% |

Exact forecast values can vary by about 1 point with the scikit-learn version (35.0% with 1.7.2, 36.0% with 1.9.1).

Alerts per rule, April-September (all periods): A1 0, A2 0, A3 0 (every logged reading is below 25 ppm; peak 17.5 ppm),
A4 4 episodes + 1 "getting worse" (09-09: 6 detections in 14 days vs 3 when first flagged; all GD-A-04, none at GD-B-01 or GD-C-01),
A5 4 + 1 "getting worse", A6 1 (6 Plant B detectors), A7 0; setpoint_offset 5 (Plant A: UC-3/4 Pre-Weigh = E11, and UC-6 Ready To Eat,
+5.6F above its 35F setpoint all season, not in the answer key; Plant B: UF-1 06-10 to 06-25, +28.2F on 06-10; UF-3 and UF-4
06-28 to 06-30, about +5.7F); setpoint changes 16 (Plant A: UF-3/UF-4 18 -> 10F at 20:00 on 06-04, back to 18F between 06-04 23:00
and 06-09 00:00; Plant B: 12, e.g. UC-3 Filling 55 -> 45F at 22:00 on 06-25); slow-fault episodes 24 (47 before Phase 4b: the 23
removed were spiral and blast-freezer drift and peak episodes); short 15-minute readings 974 (432 part of an alert, 542 information;
64 information on real June days); receipts out of spec 45 records -> 36 carrier-week alerts (A 2, B 34);
long door openings 83 records -> 81 door-day alerts (61 new) + 1 ongoing issue (Plant A D4, 07-16 to 09-29, 22 openings; E09);
report_missing 43 data-health notices. The "several cold rooms" Attention rule needs 2+ hours and fires 0 times on this history:
the 3 candidates (Plant B 09-14, Plant C 05-11 and 08-23) were one-hour blips.

Unmatched Plant C plant events (explained by hand, Phase 1 follow-up):
- 05-11 11:00-12:00 (Monday, production): Front Middle Cooler 42.5F at 11:00 (expected 36.3F), then Bulk Cooler 2 40.6F and
  Front Left 36.9F at 12:00; normal by 13:00. Dairy delivery at door D1 11:07, door D3 open 10:53-11:26, dry goods at D1 11:29;
  74F outside; no sanitation. A delivery explains it; it is labelled "explained: receiving".
- 08-23 22:00 (Sunday, plant down): Bulk Coolers 1 and 2 40.7/40.6F (expected about 37F), Front Left 36.7F, one hour only.
  No sanitation, delivery or door activity near 22:00, outdoor 72F and falling. Not explained by the records; the two bulk
  coolers read almost identically every hour, so a shared defrost cycle is likely, but no defrost schedule exists to confirm it.

### Phase 4 and 4b: real June and the 6 client reviews (`review_check.py`, `review_writer.py`)
- Still missed by us (20): Plant B cook rooms (late-evening peaks; far above the 47F setpoint the reviewer calls aspirational;
  not cold rooms, so not setpoint-checked); Plant C Protein Room Front on 06-01 (its learned normal is about 61F at midday, so
  50-61F is not unusual for it; caught from 06-02 as E24), 3-Lane Chiller and Chicken Salad on 06-01/06-02 (before Phase 4b they
  were caught only inside blast-freezer plant events); Plant B UF-1/UF-2 afternoon spikes (06-02: 34.6F at 16:00 vs 18.2F expected,
  but the learned spread is 7.6F, z 2.2; 06-04, 06-30); UF-4 warmer than UF-3 on 06-02; V4 pump pressure 8.8 at 08:00 on 06-02
  (hourly value; the 15-min low is not beyond the band); Protein Room Back small rises; HVAC-1 (context); blast freezer on 06-25
  (now not judged in June: no schedule); Bulk Coolers' higher day-average baseline (06-01); the C-01 suction-temperature claim
  (06-01; the -395F it cites is not in the data, SC03); SF-2 single reading 72.4F at 10:00 (06-04, reboot day).
- Now shown as information, not alerts (10): compressor rotation and loads (06-01, 06-25, 06-30), C-01 near its limits at
  start-up (06-01), HPR receiver average 16.6% and low 3.2% (06-02, two items), Front Middle Cooler 43.1F at 12:30 (06-02),
  UC-5 42.8F at 02:30 (06-04), discharge pressure 156.5 / 173 psig and V-4 pump dip 7.3 psig at 16:15 (06-30). A short reading
  counts only when it is within an hour of a time the reviewer names; a sensor claim needs a sensor notice.
- Extra from us (2): Plant B discharge pressure on 06-04 (the reboot day, 2 of 6 Plant B reports).
- The answer key calls 20 of our real-June alerts on review days false; the reviewer flagged 18 of those too. The answer key has
  no June operations records, so the June false-alert count overstates noise.
- Phase 4c (2 hours for every rule, standing items over data days, "getting worse"):
  - 06-02 C was Attention from the plant-event rule: 3+ sensors off normal at 01:00, escalated because Bulk Coolers 1 and 2
    (41.9/42.0F) were above 41F in that hour. Neither the plant event nor that escalation needed 2 hours. Both now do.
  - Rule durations: sudden 2-3 h, food safety 2 h, receiver 2 h, several cold rooms 2 h, plant event 2 h (was 1), 2+ rooms above
    41F 2 h (was 1). Compressor trip "all load gone" stays 1 hourly row: with 2 hours, E14 (08-19 power trip, load 0 only at
    15:00) is still caught the same day but only at Attention, without the Critical trip alert. Client/team decision.
  - The 2-hour plant event removed 21 Jul-Sep false alerts (B 24 -> 4) and cost 2 reviewer matches that were only caught inside
    one-hour plant events (06-01 B UF-1/UF-2 warmer; 06-04 C Preweigh 70.1F at 00:45).
  - Standing items over days with data: Pre-Weigh on 06-25 is a standing item again (was "new" after the 06-11..06-24 gap).
    "Getting worse" fires 4 times (UC-6 04-09 9 h vs 4; UC-6 06-09 peak 52.8F vs 45.1F; Pre-Weigh 06-09 6 h vs 3 and 06-28
    z 31.3 vs 13.7). It does not fire on 06-02 A: Pre-Weigh was above 41F for 12 hours, but the worst of the previous 7 data days
    was 8 hours (simulated 05-28/05-29), and the peak 54.2F is below 56.3F. The reviewer compared with 06-01 only (3 hours).
    Note the previous 7 data days for early June are simulated May, which does not match the real late May (SC06).
- Plant status vs the reviewer (18 plant-days; 7 the same):

| Group | Plant-days | Why |
|---|---|---|
| Same as the reviewer (7) | 06-01 A, 06-02 C, 06-04 B, 06-25 B, 06-25 C, 06-30 A, 06-30 C | |
| Correct by the client's definition (4) | 06-09 A, 06-09 B (Critical) | receiver at 0% during production; compressor trip with no backup |
| | 06-09 C (Attention) | Front Middle Cooler above 41F at 16:00, 17:00, 18:00 (41.6, 44.9, 41.3F) |
| | 06-25 A (Attention) | UC-26 C. Temp. Rm above 41F in all 24 hours (setpoint 36F); on the previous June data days it had 0-1 hours above 41F, so it is new, not chronic, in the data. Pre-Weigh is now a standing item |
| Lower by design (4) | 06-01 B (Watch) | the 08:00 compressor rotation is lead/lag (E19): information in Equipment status |
| | 06-01 C (Healthy) | Back Dock 248F is a broken sensor (E21: notice); Protein Room Front inside its own warm learned normal (open question: food-safety rooms) |
| | 06-04 C (Watch) | Protein Room Front 77.1F is not a cold room and Plant C has no setpoints (open question) |
| | 06-30 B (Watch) | engine room 86F is below our 95F escalation (open question); compressors are information; cook rooms are not cold rooms |
| Logic gap (1) | 06-02 B (Healthy) | UF-1/UF-2 afternoon spike (34.6F at 16:00 vs 18.2F) is inside the wide learned spread (7.6F, z 2.2) |
| Borderline (2) | 06-02 A (Watch) | Pre-Weigh 12 h above 41F is a standing item; not a doubling of the worst recent data day (8 h) |
| | 06-04 A (Watch) | the plant event (00:00-01:00) had 2+ rooms above 41F in one hour only; Pre-Weigh and UC-6 stayed above 41F 01:00-05:00 but are standing items; the UF-3/UF-4 02:45 spike is part of the open 06-02 episode |

- Rebuilt reviews (`outputs/reviews/review_<date>.md`, `side_by_side.html`): five parts, every number footnoted to its row,
  15-minute highs and lows (June 9 discharge pressure low 72.52 psig at 09:45, not the 77.1 hourly row). Of 274 reviewer
  numbers compared, 257 equal ours; the 17 that differ are 5 hourly values quoted as daily highs/lows and 12 rounding or
  truncation differences (about 0.1, or 104.8 quoted as 105). 5 more reviewer numbers come from readings our cleaning rejects
  (Back Dock 200F+, V2 Liqui -18.9%) and are not reported as temperatures. Known review errors are listed next to the data:
  "lowest reading 77 psig" (72.52), "156°F at 14:00" (psig; 161.3 at 14:00), "vs 9 psig avg" (12.9), "all 9 reports" on 06-09
  (8: Plant B Valve Group missing), "within 0.5F of setpoint" on 06-04 (UC-23/24 2.8F below its 38F setpoint).

## Phase 2: simulated test bench (frozen v3 scored on it; approved 2026-11-25)
Approved result (blind run): 27 of 30 should-alert faults caught; 16 of 18 must-not faults raised no wrong alert. Limits
accepted with it: a small sample (1-2 instances per size in one blind run) and a bench quieter than the real data at
Plant C (0.2 false alerts a week on the bench against 1.2 on real July-September).

`tools/simulate.py` makes extra days after the real history (2026-10-01 onward: 56 burn-in days, then 140 scored days =
20 weeks) and injects labelled faults; `tools/run_sim.py` runs the frozen v3 detection steps unchanged on that dataset
(only the data-location settings point it there, and it refuses to run if the rule fingerprints differ);
`tools/score_sim.py` alone reads the labels. Each run's manifest records the bench code fingerprints.
- Normal days: for every plant and day, a real April 1 - May 19 day of the same weekday (runs of consecutive real days,
  so chronic rooms, weekly patterns and midnight compressor hand-overs stay real; Plant B jumps only to a day with the
  same compressors running), re-weathered with another day's outdoor temperatures through each sensor's learned
  weather slope, plus AR(1) noise (0.2 x normal spread); 15-minute data with the donor's own 15-minute highs and lows;
  operations records (schedule, receipts, doors, detector readings) moved with the donor day. Check: sensor means within
  0.04-0.2 units of the real ones (median), spread ratio about 1.0.
- Cleaning: `tools/cleaning_rules.py` copies 00_data_cleaning/build.py's flags; re-flagging the real data from value_raw
  reproduces every one of the 715,440 stored flags.
- Faults: receiver to 0% (June 9 deviations of the other sensors), compressor trip, food safety, ammonia readings
  (30/160/320 ppm), growing small detections, E10-type ammonia loss, nightly peak rising (E03 shape), slow receiver drop
  (E10 shape), real calibration due dates; must not alert: stuck / dead / impossible-jump sensors, washdown and delivery
  warm-ups, a missing report, zero-filled hours.
- Blind run `blind1`: random seed; labels and seed only in `~/cci_blind_labels/blind1_labels.csv` (kept by the project lead);
  1-2 instances per size. Open run `open1` (seed 7, 2 per size) was used only to find bench bugs before the blind run.
  Bench fixes made on the open run were all bench bugs (injection timing, label windows, midnight compressor states,
  day-to-day persistence, overlapping faults, burn-in length); no detection rule was changed. Results:
  `outputs/sim/<run>/score_*.csv` and `outputs/bench_v3_scorecard.csv`.

| Bench result (frozen v3) | Blind run `blind1` (official) | Open run `open1` (check) |
|---|---|---|
| Should-alert faults caught | 27 of 30 | 32 of 36 |
| Must-not faults with a wrong alert | 2 of 18 (zero-filled hours; washdown large) | 4 of 18 (zero-filled hours; 3 washdowns) |
| False alerts per plant per week | A 1.3, B 0.5, C 0.2 (real Jul-Sep: A 1.4, B 0.3, C 1.2) | A 1.4, B 0.1, C 0.1 |
| Operations exceptions / total alerts per week | A 0.6 / 3.2, B 1.0 / 2.0, C 0.4 / 1.1 | A 0.7 / 3.8, B 1.6 / 2.3, C 0.4 / 1.0 |

| Fault type (blind run) | Caught by size (small / medium / large) | Lead time (median) | Smallest size reliably caught |
|---|---|---|---|
| Receiver to 0% (1 / 2 / 4 h) | 1/1, 2/2, 2/2 | same hour (Critical from 2 h; 1 h shows as Attention through the coolers) | 1 h |
| Compressor trip (30 / 75 / 180 min) | 0/1, 1/1, 2/2 | under 15 min | 75 min (a 30-min trip is seen only if it spans an :00 reading) |
| Cold room above 41F (1 / 2 / 4 h) | 1/2, 1/1, 2/2 | under 1 h | 2 h (1 h is caught only when it covers two hourly rows) |
| Ammonia reading (30 / 160 / 320 ppm) | 1/1, 1/1, 2/2 | same hour (A3 Attention, A2/A1 Critical) | 30 ppm |
| Growing small detections (1->3, 1->7, 2->7 a week) | 1/1, 1/1, 1/1 | 7-10 days | smallest tested |
| Ammonia loss (detections + receiver drop) | medium 1/1 | 10 days (Attention, A5) | tested size |
| Nightly peak rising (0.5 / 1 / 2 F a day) | 1/1, 1/1, 1/1 | 9 / 4 / 3 days | 0.5 F/day |
| Receiver slow drop (0.1 / 0.2 / 0.4 % a day) | 0/1, 1/1, 1/1 | 12-16 days | 0.2 %/day (0.1 %/day alone is missed; caught only with detections, A5) |
| Calibration due dates in the period | 2/2 | on the due day | - |

What the bench shows about v3 (no rule changed; for decisions):
1. Hourly data limits: trips shorter than an hour and food-safety excursions near 1 hour are seen only when they cover
   :00 readings. The client's 30-minute rule needs the 15-minute data as an input (Phase 5 intake).
2. Zero-filled exports are read as real zeros: the cleaning code flags zero-fill only for the one known file
   (PlantA_2026-09-15), so a new one raised a Critical compressor trip, plant events and a drift at Plant B. A general
   zero-fill check belongs in the Phase 5 intake (not a detection rule).
3. Washdown: warming that pushes already-warm rooms (Plant A Pre-Weigh, UC-6) above 41F for 2+ hours raises food-safety
   Attention by design (never explained away); and in the open run a washdown over Plant C Preweigh's 03:00 peak raised
   peak_rising (the daily-peak rules were not sanitation-aware; fixed in v3.1, see below).
4. Broken sensors (stuck, dead, impossible jumps; 6-72 h), delivery warm-ups and missing reports: no wrong alerts in either run.
5. Slow faults are caught in days, not hours: peaks 3-9 days, growing detections 7-10 days, receiver drops 12-16 days.
6. Bench limits: about six weeks of donor days are reused, so a rare donor pattern recurs (for example an early-morning
   V4 level transfer that raises a few Plant A sudden alerts); the simulated dates carry spring weather; 15-minute data
   is synthesised; one blind run with 1-2 instances per size is a small sample, so "reliably" means every instance in it;
   the bench is quieter than the real data at Plant C (false alerts 0.2 a week against 1.2 on real July-September).

### Rule change v3.1: sanitation-aware daily-peak rules (approved and frozen 2026-11-25)
- Change (detect.py only): a peak_rising or peak_trend day on a washdown room (WASHDOWN: Plant A UC-3/4 and UC-5..8;
  Plant C Protein Rooms Front/Back, Preweigh, Vacuum Packaging) whose 15-minute peak time falls in a scheduled sanitation
  window is "explained: sanitation window" and does not notify. Same windows and the same 1-hour allowance as the hourly
  explanations (one shared function). The rolling peak normal is learned as before.
- Real data: scorecard byte-identical to v3 (`scorecard_v3_1_frozen.csv`); all 24 slow-fault episodes and every event
  identical. June has no sanitation schedule, and July-September had no peak alerts on washdown rooms.
- Bench (same data, regenerated from the seeds; every other alert file identical):

| Bench | v3 | v3.1 |
|---|---|---|
| blind1 caught / must-not wrong | 27/30, 2/18 | 27/30, 2/18 |
| open1 caught / must-not wrong | 32/36, 4/18 | 31/36, 3/18 (Plant C washdown +2F no longer raises peak_rising) |
| False alerts per week (blind1; open1) | A 1.3, B 0.5, C 0.2; A 1.4, B 0.1, C 0.1 | unchanged |
| Cost: peak faults on Plant C Preweigh's 03:00 spike | caught in 3 days (open1 small; blind1 large) | open1 small (0.5F/day) missed; blind1 large caught in 8 days |

- Why the cost: Plant C Preweigh's recurring 03:00 peak is the washdown itself. On sanitation nights (00:00-05:00) the
  peak is at 03:00 on 97% of nights (median 69.4F); on the other nights (Mondays) only 7% (median 54.9F). A peak fault the
  bench puts on that spike looks exactly like a warmer washdown, so v3.1 shows it as explained (in the daily review) and
  pages only on non-sanitation nights.
- Option for the project lead (not applied; needs approval): explain only the one-night rule (peak_rising) and keep the
  14-night trend (peak_trend) notifying, since a rise over 14 nights is not one washdown. Estimated on the same bench by
  re-labelling v3.1's alerts: open1 32/36 caught (the small Preweigh fault in 12 days), 3/18 wrong; blind1 27/30, the
  large fault in 5 days; no other change (`outputs/sim/<run>/v3_1_trend_kept/`).

## Phase 3: advanced models (each compared with frozen v3.1 on the real replay and the bench; only winners kept)
Tools: `tools/compare_real.py` (v3.1 alone vs v3.1 + a candidate's alerts, same `score.py`), `tools/run_sim.py --extra`
(candidate run after the frozen steps), `tools/score_sim.py --with ... --tag ...`, `tools/bench_scorecard.py --compare`.
Candidates write to `outputs/candidates/` and are not part of `run_all.py` or the frozen rules until approved.

### Bench v2 (fix found while testing model 1)
The Phase 2 bench put a weather term on compressor readings. Their April-May "weather slope" is the lead/lag duty, not
physics (C-02 motor load 3.7% FLA per F, slide valve 3.8%, discharge temperature 4.9F per F), so simulated C-02 read
-62 to +148% FLA (23% of hours negative) and discharge temperature up to 280F. Bench v2 has no weather term on compressor
readings (as it already had no noise there); a range check now finds no simulated compressor reading outside the real range
except injected faults. The fix changes the donor-day sequence, so every fault moves: open1/blind1 stay the Phase 2 record
(bench v1); open2 (seed 11) and blind2 (random seed, labels in `~/cci_blind_labels/blind2_labels.csv`) are bench v2 with
all Phase 2 faults plus 9 compressor slow faults (`--compressor-faults`, one per size; 28 days on a running C-01, C-02 or C-03,
changed only while it runs, then repaired):
compressor_wear (motor load +0.05 / 0.1 / 0.2 % FLA a day at the same slide valve; E18 is about 0.1), oil_filter (filter
differential +0.03 / 0.06 / 0.12 psid a day, oil pump pressure 0.4 psi lower per psid; the C-02 July-September pattern is
about 0.12), oil_hot (oil separator +1 / 2 / 3F; E16 is about +3F). Frozen v3.1 on bench v2 (the new baseline):
blind2 25 of 38 caught (25 of 29 without the compressor faults), 1 of 18 must-not with a wrong alert (zero-filled hours),
false alerts per week A 1.5, B 0.2, C 0.3; open2 31 of 45 (31 of 36), 2 of 18, A 1.7, B 0.2, C 0.2.
Bench v1 results in Phase 2 at Plant B (trips, false alerts) were made with the distorted C-02 readings.

### Model 1: compressor-aware health check (`compressor_health.py`) - WINNER, adopted in v3.2
- Method: Plant B, each machine against itself, running hours only (load > 5% FLA this hour and the hour before), at the
  same operating point. For motor load, oil pump pressure, oil filter differential, oil temperature and oil separator
  temperature: a Huber regression on the machine's own April-May running hours with slide valve, suction and discharge
  pressure as inputs; daily mean residual (6+ running hours); z against the April-May daily median and MAD; EWMA (0.3) over
  running days only, so lag weeks are skipped instead of compared (E19). Alert when the EWMA is beyond 3.5 in the failure
  direction (load up, oil pressure down, filter up, oil hot) and at least the practical size (2% FLA, 5 psi, 1 psid, 2F) on
  2 running days in a row -> Watch, rule comp_health. Episodes merge across up to 7 days; a new one within 14 days is
  standing. Not judged: real June (8 days from a different operating point, e.g. C-03 oil 146F against 112F in April-May; no
  June normal can be learned), and C-04 (standby; fewer than 10 April-May running days). Discharge temperature is not used
  (it follows condensing conditions; adding it gives 2 extra C-02 alerts). Inputs: controller readings only.
- Real replay (`outputs/phase3/real_compressor.csv`):

| Real replay | v3.1 | v3.1 + compressor model |
|---|---|---|
| Events caught / targets met | 15/17, 15/17 | 17/17, 17/17 |
| E16 C-1 oil (weak) | missed | Watch 07-17, 9 days after C-1 returned to service: oil separator +3.4F at the same load |
| E18 C-3 bearing (weak) | missed | Watch 08-03 (46 days before the 09-18 shift-log note): motor load +6.3% FLA at the same slide valve by 09-28 |
| Should-not wrong alerts (8 cases, incl. E19 lead/lag) | 0 | 0 |
| False alerts per week Jul-Sep | A 1.4, B 0.3, C 1.2 | A 1.4, B 0.4, C 1.2 (+1: C-02 oil filter, see below) |
| False alerts real June | 24 | 24 (June not judged) |
| Total alerts per week Jul-Sep | A 4.6, B 4.0, C 2.3 | A 4.6, B 4.3, C 2.3 |

- Bench v2 (`outputs/bench_v3_1_bench2_scorecard.csv` vs `outputs/bench_v3_1_compressor_scorecard.csv`):

| Bench v2 | v3.1 | v3.1 + compressor model |
|---|---|---|
| blind2 caught / must-not wrong / false alerts per week | 25/38, 1/18, A 1.5 B 0.2 C 0.3 | 30/38, 1/18, unchanged |
| open2 caught / must-not wrong / false alerts per week | 31/45, 2/18, A 1.7 B 0.2 C 0.2 | 36/45, 2/18, unchanged |
| Motor-load wear (0.05 / 0.1 / 0.2 % FLA a day) | 0 of 3 per run | blind2: -, 24, 25 days; open2: -, 25, 12 days; smallest 0.1 (E18's rate) |
| Oil filter (0.03 / 0.06 / 0.12 psid a day) | 0 of 3 | blind2: -, 20, 19 days; open2: -, 26, 12 days; smallest 0.06 |
| Hot oil (+1 / 2 / 3F) | 0 of 3 | large only: 4 and 9 days; smallest +3F (E16's size) |

- Sensitivity (real replay): E16 and E18 are caught at every setting tried (z limit 3, 3.5, 4, 5; practical sizes x0.5,
  x1, x1.5; slide valve alone as input); the only other alert is the C-02 filter (plus C-02 oil pump pressure at half sizes).
- Unlisted finding: C-02 oil filter differential rises from 1.4 psid (April-May, sigma 0.15) to 9.9 psid on 09-30, from
  about 07-20, and its oil pump pressure sags about 2.5 psi; the handheld field rounds read the same (1.4 on 07-04, 3.5 on
  08-05, 5.8 on 09-04). An oil-filter PM on B-C-2 is recorded as completed on 08-24, yet the differential kept rising. Not in
  the answer key, so it is scored as a false alert (open question 11).
- Limits: E16 is caught through an oil-separator offset, not the oil-pressure drop the answer key looked for ("NOT
  VERIFIED"); it is the only C-01-specific shift in the data. On the bench, normal compressor days are copies of April-May
  donor days, so the model sees in-sample normal data (false alerts on the bench are optimistic). One instance per size.
  Lead times are days to weeks: this is an early-warning Watch, not a trip alarm.
- Adopted in v3.2 (approved 2026-11-25), together with the sanitation variant; see "Rule change v3.2" below.

### Rule change v3.2 (approved and frozen 2026-11-25)
1. Compressor health (model 1) is a detection rule: `compressor_health.py` is in the frozen files, `run_all.py`,
   `tools/run_sim.py`, the scorer, the console export and the review check (`alerts_compressor.csv`, family controller).
2. Sanitation: only the one-night peak_rising alert is explained by a sanitation window; the 14-night peak_trend notifies.

| Check | v3.1 | v3.2 |
|---|---|---|
| Real: events caught / targets met | 15/17, 15/17 | 17/17, 17/17 (E16 07-17, E18 08-03, both Watch) |
| Real: should-not cases (8) | 0 wrong alerts in each | 0 wrong alerts in each |
| Real: false alerts per week Jul-Sep | A 1.4, B 0.3, C 1.2 | A 1.4, B 0.4, C 1.2 (the C-02 oil filter) |
| Real: false alerts real June | 24 | 24 |
| Real: total alerts per week Jul-Sep | A 4.6, B 4.0, C 2.3 | A 4.6, B 4.3, C 2.3 |
| Real: reviewer items we also show | 76 of 98 | 76 of 98 |
| Bench v2 blind2: caught / must-not wrong / false alerts per week | 25/38, 1/18, A 1.5 B 0.2 C 0.3 | 31/38, 1/18, unchanged |
| Bench v2 open2: caught / must-not wrong / false alerts per week | 31/45, 2/18, A 1.7 B 0.2 C 0.2 | 36/45, 2/18, unchanged |

The sanitation variant changes no real alert. On bench v2 it recovers the Plant C Preweigh peak fault that v3.1 explained
away (blind2 medium: missed -> 6 days; open2 large: 9 -> 5 days) and adds no wrong or false alert; the five compressor
faults per run come from model 1.

Said plainly about the compressor rule:
- E16 is caught through an oil-separator temperature offset on C-01 (+3.4F at the same load from its return to service),
  not through the oil-pressure drop the answer key describes; C-01 oil pump pressure shows no drop at the same load.
- It does not judge real June: there is no June compressor normal, so the only real check of this rule is July-September.
- Its bench results are optimistic: normal compressor days on the bench are copies of April-May donor days, the same days
  the rule learns its normal from, and each fault size appears once per run.

### Model 2: 24 / 48 / 72-hour quantile forecast (`forecast.py`) - adopted as the console forecast (2026-11-25)
- Method: issued at the end of day D for every hour of D+1, D+2, D+3; P10 / P50 / P90 from HistGradientBoosting with quantile
  loss (one model per horizon and quantile; 300 iterations, learning rate 0.05, 31 leaves, seed 0), trained on April-May.
  It predicts (value - rolling normal) / spread. Inputs, all known at the end of day D: the same hour on day D, the same
  hour a week before the target, the rolling normal as of day D (the first same-day-type day after D, whose median learns
  only from days up to D), how far day D ran from normal (whole day, last 6 hours), production on the target hour and on
  the same hour of day D, sanitation on the target hour (the schedule is known in advance), hour, weekday, sensor role and
  unit. Weather stand-in (fair, never the actual future temperature): the outdoor temperature at that hour on day D and the
  mean for that hour over the last 7 days. Same sensors as the current forecast (no context points, no compressors).
- Baselines on the same hours: copy the last day (= "copy yesterday" at 24 h; at 48 / 72 h the last day that is known at
  issue time), same hour last week, the rolling normal, and the current next-day forecast (`forecast.py`, 24 h only; it uses
  the observed outdoor temperature and a weather-adjusted expected value, so it sees the future weather). An "oracle" P50 with
  the actual outdoor temperature is fitted only to measure what a perfect weather forecast would add.
- Before vs after (MAE in each sensor's units, all sensors; `outputs/phase3/forecast_before_after.csv`):

| Data | Horizon | Copy last day | Same hour last week | Rolling normal | Current forecast (sees weather) | P50 (new) | P50 vs copy / vs last week | P10-P90 coverage (target 80%) |
|---|---|---|---|---|---|---|---|---|
| Real Jul-Sep (test) | 24 h | 2.38 | 1.72 | 1.83 | 1.50 | **1.42** | 40% / 17% better | 77% |
| | 48 h | 3.12 | 1.71 | 1.85 | - | **1.49** | 52% / 13% | 75% |
| | 72 h | 3.18 | 1.70 | 1.83 | - | **1.45** | 54% / 15% | 74% |
| Real June (check) | 24 h | 4.42 | 4.31 | **3.54** | 3.83 | 3.98 | 10% / 8% | 49% |
| | 48 h | 4.77 | 4.17 | **3.54** | - | 3.82 | 20% / 8% | 45% |
| | 72 h | 4.02 | 4.17 | **3.55** | - | 3.85 | 4% / 8% | 44% |
| Bench v2 blind2 (Nov-Apr) | 24 / 48 / 72 h | 2.60 / 3.20 / 3.27 | 1.52 | 1.67 | - | **1.42 / 1.45 / 1.43** | 45-56% / 5-6% | 77% |
| Bench v2 open2 | 24 / 48 / 72 h | 2.61 / 3.21 / 3.27 | 1.50 | 1.67 | - | **1.42 / 1.45 / 1.43** | 45-56% / 3-5% | 78% |

- By sensor group (real July-September): cold rooms, other rooms and system points 18-27% better than both naive
  baselines at every horizon; freezers far better than copying the last day (the spirals follow production) and level with
  last week (-2% to +4%); engine rooms WORSE than copying the last day (-8% to -30%; better than last week by 3-18%).
- Weather: the oracle with the actual outdoor temperature improves P50 by at most 0.02 (1.49 -> 1.47 at 48 h, none at 24 and
  72 h), so the fair stand-in costs almost nothing here (this replaces limit 6 for the new forecast).
- Explain misses (`outputs/forecast_misses.csv`, summary `forecast_misses_summary.csv`): a miss is an hour outside P10-P90
  by at least the practical size (cold rooms 2F, freezers 5F, engine rooms 8F, other rooms 5F; 10 psig, 5 psid, 8% level,
  15% open); consecutive hours are one miss. Reasons in order: an alert on that sensor, or a compressor trip or empty
  receiver at the plant up to 3 hours before (detection); a sanitation window (washdown rooms); a temperature-controlled
  delivery in the 3 hours before (freezers and cold rooms reading warm; weak: 3-5 such receipts a day); a long door opening at
  a door that serves the room; production different from day D at that hour; a weather surprise (5F+ from both stand-ins and
  the oracle P50 within the practical size); else unexplained.
  - Real July-September: 2,748 / 2,882 / 2,906 misses at 24 / 48 / 72 h; 45% / 56% / 62% given a reason (detection about 300
    each; production schedule different from day D 530-980, more at longer horizons). Real June: 29-32% given a reason.
  - Unexplained misses are 95% one or two hours, spread over all hours and both directions; most are on Plant C Bulk Coolers
    1-2, Front Middle Cooler and Protein Room Front and Plant B SF-1/SF-2: hour-to-hour noise about the size of the 2F
    practical limit, not a hidden cycle.
  - Bench check (labels read only by `tools/score_forecast_sim.py`): of the misses inside injected should-alert faults, 86%
    (open2) and 88% (blind2) are put down to the detection alert; washdown and delivery warm-ups to sanitation, delivery or
    their own explained alerts; zero-filled hours to the (wrong) alerts they raise, since the intake cannot see them yet
    (Phase 5). Misses outside any fault: 52% given a reason on both runs.
- Verdict: a winner on July-September and on the bench (beats both naive baselines at every horizon, and beats the current
  next-day forecast at 24 h without seeing the future weather). Not a winner on real June: the plain rolling normal is
  better (3.54 against 3.82-3.98), the current forecast is better at 24 h (3.83 against 3.98), and P10-P90 covers only 44-49%
  of real June hours (real data is noisier than the April-May months it learned from). On July-September coverage is 74-77%
  against the nominal 80%.
- Limits: real June is 8 days, and its 24 h targets on 06-01 are issued from simulated 05-31; bench "last week" is strong
  because donor days repeat; miss reasons are associations in the records, not proven causes; engine rooms are better served
  by copying yesterday.
- Adopted (approved 2026-11-25) with two fixes, replacing the next-day forecast that used the observed future weather.
  `forecast.py` is the quantile forecast; `run_all.py`, the scorecard and the console use it (the console shows tomorrow's
  P50 dashed and its P10-P90 band shaded). Both fixes use only forecasts whose target hour is past at the end of day D:
  1. Method choice per plant, sensor group and horizon: quantile P50, the rolling normal or copy the last day, whichever
     had the lowest error (MAE in spreads) over the group's last 14 target days with data (quantile P50 until 7 days exist).
  2. Conformal band per sensor and horizon: the chosen point plus the quantile model's P10/P90 offsets, widened or narrowed
     by the 0.8 x (n+1)/n quantile of the sensor's recent band errors (last 14 target days with data, at least 2), for 80%.
  The models are fitted once and saved (`outputs/models/forecast_models.pkl`), so a night only predicts.

| Data (MAE in each sensor's units) | Horizon | Rolling normal | Copy last day | Quantile P50 | Forecast (after both fixes) | vs rolling normal | P10-P90 coverage before -> after calibration |
|---|---|---|---|---|---|---|---|
| Real Jul-Sep, all hours (92 days) | 24 / 48 / 72 h | 1.86 / 1.87 / 1.88 | 2.39 / 3.13 / 3.26 | 1.48 / 1.55 / 1.53 | 1.51 / 1.58 / 1.53 | 19% / 16% / 18% better | 77 / 75 / 74% -> **81 / 82 / 82%** |
| Real June, all hours (8 days) | 24 / 48 / 72 h | 3.79 / 3.80 / 3.80 | 4.17 / 5.37 / 4.52 | 3.88 / 3.87 / 3.79 | 3.92 / 3.94 / 3.79 | 3% / 4% worse, level at 72 h | 49 / 46 / 48% -> 55 / 53 / 55% |
| Real June, hours with all baselines (06-01, 06-02, 06-04) | 24 / 48 / 72 h | 3.54 / 3.54 / 3.55 | 4.42 / 4.77 / 4.02 | 3.98 / 3.82 / 3.85 | 3.98 / 3.82 / 3.85 | 13% / 8% / 9% worse | 49 / 45 / 44% -> 50 / 47 / 44% |
| Bench v2 blind2 (Nov-Apr) | 24 / 48 / 72 h | 1.67 | 2.60 / 3.20 / 3.27 | 1.42 / 1.45 / 1.43 | 1.41 / 1.42 / 1.41 | 16% / 15% / 16% better | 77% -> **80%** |
| Bench v2 open2 | 24 / 48 / 72 h | 1.67 | 2.61 / 3.21 / 3.27 | 1.42 / 1.45 / 1.43 | 1.41 / 1.44 / 1.41 | 16% / 14% / 15% better | 78% -> **80%** |

  - Method choice on July-September: quantile P50 61-69% of hours, rolling normal 24-32%, copy the last day 5-12%. Engine
    rooms switch to copying the last day (24 h error 2.38 -> 1.85), as limit 6 said they should; freezers lose a little
    (3.48 -> 3.69 at 24 h), so overall the choice is level with the plain quantile P50 (1.51 against 1.48 at 24 h).
  - Real June: the fixes learn from recent errors, and in early June those are simulated May days, where the model is
    well calibrated, so nothing changes at first. As real June days enter the 14-day window, the band widens (median
    calibration 0 -> 0.5 spreads by 06-30) and coverage rises to 60-69% on 06-09, 06-25 and 06-30; the rolling normal is
    chosen for up to 12% of hours by 06-30. Eight scattered days are not enough to reach 80%. The nightly runner feeds real
    nights in, so the calibration will follow real data from the first two weeks of live use.
  - On the hours where copy the last day and last week also exist (only 06-01, 06-02, 06-04, all issued from simulated May),
    the rolling normal stays better (3.54 against 3.82-3.98).

## Phase 5: new-data intake and the one-night runner (2026-11-25)
- Intake (`intake.py`, version 1.0): one night's raw controller exports (both layouts) -> parsed with
  00_data_cleaning/parse.py, cleaned with build.py's rules (through `tools/cleaning_rules.py`), checked, and appended to
  a working dataset (`outputs/live/data`; `data/cleaned_v2` is never changed; a night taken in again replaces its rows).
  Checks in the intake report: parse problems, expected reports missing, new points, usual points missing, report-body date
  different from the file name, sensor flags. Missing reports, zero-filled hours, new points and parse problems become
  data-health notices (not alerts).
- General zero-fill check (not a detection rule): an hour of one export file is zero-filled when at least 80% (and at
  least 3) of its never-zero points read exactly 0.0; never-zero = exactly 0 in under 1% of the point's real hours (new
  points: temperatures and pressures that are not setpoints or compressor readings). Those hours get the same flag as
  build.py's one known file (export_truncated_zero_fill; value_clean blank) and a notice.
  - Over all 511 real export files it flags exactly one: PlantA_2026-09-15, hours 14-23 (E08), the file build.py names.
  - Rebuilding real nights from their raw files reproduces `data/cleaned_v2` exactly (hourly rows, daily summaries and
    coverage notes) on 24 plant-nights: 04-02, 06-04 (Plant B's June 4 data in files named 06-05), 06-09 (June per-report
    files; Plant B Valve Group missing), 08-20 (no Plant B export), 09-15 (zero-filled, now found by the general check),
    09-28, 09-29, 09-30 (`python intake.py --verify ...`).
  - Bench v3 (`tools/simulate.py` now cleans with the same check; `--build-py-only` for v1/v2): frozen v3.2 on blind2 has
    0 of 18 must-not faults with a wrong alert (was 1: the zero-filled export), open2 1 of 18 (was 2; the one left is the
    washdown that pushes a warm room above 41F, by design); nothing else changes (`outputs/bench_v3_2_bench3_scorecard.csv`).
- One-night runner (`run_night.py --date D [--init] [--check]`): refuses rule files that differ from frozen v3.2; takes in
  the operations records up to the end of D (replay mode: from the cleaned files; the schedule whole, as it is known in
  advance; work orders opened after D left out and later completions blanked); takes in the night's raw exports; runs the
  frozen steps, the forecast (saved models) and the console export on the working data with CCI_TEST_END = D; writes the
  morning package `outputs/live/nights/D/`: morning.md (per plant: status, what notifies today, what is ongoing, data
  health, cold rooms whose forecast band goes above 41F tomorrow), alerts.csv, data_health.csv, forecast_next.csv (72 h),
  intake_report.json, manifest.json (versions, fingerprints, raw files, step times). The working console is
  `outputs/live/app` (it shows the forecast for the day after the last data, e.g. 10-01 for 66 sensors). About 65 s a night
  (about 2 minutes for the first, which copies the history and fits the forecast once).
- Walk-forward check (`--check`, the night's alerts that start on D against the batch replay): 09-28, 09-29, 09-30 run one
  after another from a working set that ended 09-27: 6, 5 and 5 alerts, all identical. 08-19 (E14 power trip; Plant B
  Critical, Plant A A5 Attention): 10 of 10 identical. 09-15 (zero-filled night; its notice is in the package): 8 identical,
  1 different - the batch's weekly carrier alert for Carrier A also lists receipt R56935, which arrived on 09-18; the night
  run lists the receipts known by then (same start, level and status). That is look-ahead in the batch's grouping text, not
  in the night run. Running a night twice gives the same alerts and the same rows.
- Not done in Phase 5: the operations records come from the cleaned files (the client's raw operations CSVs are cleaned
  monthly by 00_data_cleaning/ops.py, not nightly); the detector calibration table is the 09-30 snapshot; no web server
  (added in Phase 6); 15-minute data is not yet an input to the detection rules (the client's 30-minute rules,
  a rule change).

## Phase 6: local server and floor console (2026-11-28)
No detection rule, threshold or model changed (frozen v3.2; `freeze_check.py`). The scorecard is unchanged.
- Server (`server.py`, Flask, local only on 127.0.0.1, no login): serves the floor console, the analyst console and the
  working data's day files. `POST /upload` takes a night's raw export files, checks each name and reads each file with the
  team's parser (a file that cannot be read is set aside and the run goes ahead without it), keeps them in
  `outputs/live/uploads/<date>/` and runs `run_night.py` for that date in the background. `GET /status` gives, per plant and
  report, received / missing / couldn't be read (from the parser check of the night's files), the intake findings
  (zero-filled hours, new points, usual points missing), the run in progress and the last run (`outputs/live/server_runs.json`).
  `POST /rerun?date=` runs the latest night again from its stored files. The server never passes `--init`, and refuses any
  night earlier than the latest one in the working data, because that night would be judged with later nights already in the
  data. `run_night.py` now refuses that too (without `--init`). One run at a time.
- Acknowledgements (`GET`/`POST /acks`): I'm on it / Fixed / False alarm with an optional note and name, appended to
  `outputs/live/acknowledgements.json` (every press is kept; the last one per alert counts). They survive a reload. No model
  reads them: a "False alarm" press is operator feedback, not a label (it could become one only with an agreed review).
- Floor console (`app/index.html`; the earlier console is `app/analyst.html`): phone first, plain words, the client's levels
  with plain labels (Critical "Act now", Attention "Today, this shift", Watch "Keep an eye on it", Healthy "All good"), each
  shown as colour + icon (a different shape per level) + word. Screens: Today (Critical banner, three plant tiles, ammonia
  safety line, cold rooms whose forecast band reaches above 41F tomorrow), To do (cards by urgency: icon, plain title, room,
  time, one line of numbers such as "48.2°F, normally 36.2°F"; groups New today / Already known / Done), Alert (one chart of
  the sensor against its normal range with the alert window shaded, three steps, the three buttons and a note, "More
  details" with the evidence, rules, z-scores and hourly table), Rooms (grid per plant with a status chip and the last
  reading; tap for today against normal plus the 72-hour forecast band; gas detectors with calibration dates and today's
  readings), Data (upload, status per plant and report, last run, re-run) and a printable daily summary.
- Day export (`export_days.py`): adds the 72-hour forecast per sensor, the detector list and the day's detector readings, and
  for every alert a plain title, the room, an icon and the line's numbers, each taken from the rule's own record (the
  worst-hour reading for controller alerts, the door log, the receiving log, the calibration table, the compressor offset;
  drift against its April-May reference). All earlier fields are unchanged (checked on all 161 days of the working data).
- The three steps per alert type are drafts written for the console; the site's own procedures come first (said under More
  details). The ammonia steps say to leave the area and follow the site's ammonia emergency plan.
- End-to-end test (`tools/test_floor_console.py`, headless Chrome through its DevTools protocol, no new packages), passed:
  - The 09-30 raw files uploaded through the Data screen at phone size: the server ran the night from the uploaded files
    in 61 s; every report of the three plants shows Received with its point count; the morning-package alerts are identical
    to the earlier command-line run (13 rows).
  - 274 screens (137 at phone size 390x844 in dark mode, 137 at desktop 1366x900 in light mode: Today, To do for each
    plant, all 15 alerts and slow faults, Rooms for each plant, all 113 sensors, gas detectors, Data, print summary, with every
    More details open): no console errors, exceptions or failed requests, and no sideways scrolling. 73,635 numbers on
    screen checked against the sources (hourly data and normals, the forecast table, the alert tables, the door and receiving
    logs, the calibration table and detector log, the coverage files, the server's files), plus 759 names, 236 fixed
    constants and 245 charts (every plotted point); no visible digit outside a checked number, name or constant. Every alert
    of the day in the rule outputs is on the To do screen, and the forecast list equals the forecast table.
  - Acknowledgements: "I'm on it" with a note survives a page reload and is in acknowledgements.json; "Fixed" moves the
    alert to Done. The test removes its own presses afterwards.
  - Status cases on a temporary working folder: a file the parser cannot read shows "Couldn't be read" and is set aside; a
    report cut out of a file shows "Missing: not in the file"; plants with no file show "Missing: no file for this plant";
    a wrong file name and mixed nights are refused (400); an earlier night is refused for upload and re-run (409); a bad
    date (400) and a bad acknowledgement (400) are refused.
  - Found and fixed while testing: `/status` failed when a night had a file set aside (a variable named like a function);
    the third step for cold rooms was split on screen; one footer date was not tagged.

## Candidate v3.3: re-baseline fix and strict scoring (NOT approved, NOT frozen)
Frozen v3.2 is unchanged in `frozen/`. `freeze_check.py` warns that `expected.py` and `detect.py` differ from v3.2, and
`run_night.py` and `tools/run_sim.py` (without `--candidate`) refuse to run these rules until the project lead approves a
version. Scorecards: `outputs/scorecard_v3_2_rescored.csv` (v3.2 alerts, with the strict score added) and
`outputs/scorecard_v3_3_candidate.csv` (= `scorecard_current.csv` on this branch).

### 1. Bug fixed: "re-baseline after 7 days" took about 16 weeks (`expected.py`)
The rolling baseline does not learn hours with |z| > 3.5, and the table above says it re-baselines after 7 rejected days
in a row. In v3.2, after 7 rejected days it added only the latest day to the window and started counting again. With a
20-day weekday window (8-day weekend window) the median needs 11 (5) new days to move, so a lasting +8F change kept
alerting for 80 weekdays (about 16 weeks) on synthetic data, not 7 days.
- Effect on real data: the Plant A engine-room weekend baseline stayed near 70F in July-August while the room ran
  78-81F (weekday baseline 78-80F). About half of all weekend hours were beyond the band (53.7%; weekdays 7.8%). 15 of
  Plant A's 18 July-September false alerts were that engine room, all on a Saturday or Sunday. Plant C 3-Lane Chiller and
  the Plant B spirals show the same weekday/weekend gap (smaller).
- Fix: when a value is rejected for the 7th day in a row, all 7 rejected days are added to the window at once.
  Weekend engine-room hours beyond the band: 53.7% -> 18.3%.
- Same issue in the daily-peak rule (`detect.py`, peak_rising): an abnormal peak was never learned, so a lasting change
  kept the normal stuck (the QFM 02:45 peak normal stayed at 22.6F through July). It now uses the same 7-day rule.
- Trade-off (intended by the design): a fault that lasts longer than 7 days becomes the new normal for the hourly sudden
  rule and peak_rising. The rules that compare with fixed references keep watching it: food safety (41F), drift (EWMA
  against the April-May normal), peak_trend, setpoint offset, compressor health.

### 2. Strict scoring next to the standard score (`score.py`, `scorecard.py`)
The standard score counts an event as caught when ANY alert touches its sensors in its window, including standing items
and explained alerts that notify no one, and for whole-plant events (E01, E02, E14) any hourly alert at that plant that
day. Strict scoring (`STRICT_POINTS`): only notifying alerts count; whole-plant events need the event's own sensor
(E01 the receiver, E02/E14 the compressor trip); a "standing item" target also needs a notifying alert. Outputs:
`score_strict_should_alert.csv`, `score_strict_false_alerts.csv`, and both false-alert lists (`score_false_alert_list.csv`,
`score_strict_false_alert_list.csv`).
Result: v3.2 is 17/17 under strict scoring too (every event has at least one notifying alert on its sensor); strict
real-June false alerts are 25 against 24 (one Plant A June 9 alert no longer matches E01). The windows themselves are
still wide (up to six months), so a notifying alert caused by something else in the window still counts; E06 is the
example (most of its v3.2 matches were weekend engine-room alerts from bug 1).

### Results: v3.2 vs candidate v3.3
| Check | v3.2 | v3.3 candidate |
|---|---|---|
| Real: events caught / targets met (standard; strict) | 17/17, 17/17; 17/17, 17/17 | 17/17, 17/17; 17/17, 17/17 |
| Real: should-not cases (8) | 0 wrong alerts | 0 wrong alerts |
| Real: false alerts per week Jul-Sep (A / B / C) | 1.4 / 0.4 / 1.2 | **0.3 / 0.3 / 1.1** |
| Real: total alerts per week Jul-Sep (A / B / C) | 4.6 / 4.3 / 2.3 | 3.3 / 4.1 / 2.2 |
| Real: false alerts real June (standard; strict) | 24; 25 | 24; 25 |
| Real: E06 first alert | 08-08 (a Saturday, before the fan event) | 08-15 (6 days after start) |
| Real: reviewer items we also show | 76/98 | 74/98 (lost: Plant A engine room "above setpoint, partly weather" 06-01 and "avg 78.5F" 06-09) |
| Real: our review-day alerts the reviewer also flagged; plant status same | 34/36; 7/18 | 34/36; 7/18 |
| Bench v3 open2 (seed 11): caught / must-not wrong | 36/45, 1/18 | 36/45 (same faults, same lead times), 1/18 |
| Bench v3 open2: false alerts per week (A / B / C) | 1.7 / 0.2 / 0.2 | 1.7 / 0.0 / 0.2 |
| Forecast 24 h Jul-Sep, better than the rolling normal | 18.8% | 17.3% (the rolling normal itself improved; forecast MAE 1.51 -> 1.52) |

- The two lost reviewer items were engine-room "Watch/Attention" notes on 06-01 and 06-09 (75.6F and 78.5F averages,
  the reviewer calls the first "partly weather"); they were caught only because the engine-room baseline was too low.
- Plant C's remaining false alerts are mostly 3-Lane Chiller (8 of 15), on weekends and weekdays; not explained by this fix.
- Not run: blind2 (its labels are kept outside the repo by the project lead). Run it with `--candidate` before approval:
  `python tools/run_sim.py --run blind2 --out v3_3 --candidate` then `tools/score_sim.py ... --labels ~/cci_blind_labels/blind2_labels.csv`.

### The design prototype now shows this model (`export_dashboard_feed.py`)
The Cold Chain Monitor design prototype (claude.ai Design canvas) used to compute its own alerts in the browser (percentile
"usual ranges", Critical/High/Medium/Low). Its screens now read only the model's results from `outputs/dashboard_feed.json`:
every alert of every family with the model's level and status (standing items and explained alerts are listed, not sent),
each sensor's verdict per day, its expected value and spread per hour (the band the sudden rule uses), and the 72-hour
forecast; the Alert rules screen lists the model's rules read-only. The readings and operations records in the file are
rebuilt from `data/cleaned_v2` and match the prototype's first hand-built file (every hourly array, rounds, work orders,
non-routine shift-log entries, detectors), except that weather, energy and schedule are now kept on 10 days with no
controller export. The file is not committed (about 6 MB); `run_all.py` rebuilds it.

### Found while testing (pre-existing in v3.2, not changed here)
Food-safety alerts ARE explained away by sanitation windows, against the rule above ("food-safety alerts are never
explained away"): `detect.py` `context()` marks an event "explained: sanitation window" when all its sensors are washdown
rooms, without checking the rule. v3.2: 50 food-safety events explained this way, 40 of them UC-7 Ready To Eat alone
(v3.3: 56, because 6 UC-7 breaches are no longer merged with the weekend engine-room alerts). They do not notify. Needs a
decision: either the text or the code is wrong.

## Limits (say these out loud)
1. Rules were refined after looking at July-September results. Each fix is general (equipment state, practical size,
   deliveries, docks, chronic rooms), not tuned to a single event, but July-September numbers are still optimistic.
   Confirm on new data before trusting exact rates.
2. Real June raises more false alerts (31 over 22 plant-days) than the simulated months: real data is noisier.
3. Slow faults are caught late: E25 freezer drift 38 days after start, E04 9 days. E10 is now 18 days (was 35) thanks to A5.
4. E16 (C-1 oil loss) and E18 (C-3 bearing) were missed until v3.2 (weekly lead/lag swaps hid them). The compressor rule
   catches E16 through an oil-separator offset, not the oil-pressure drop; it does not judge real June; its bench results
   are optimistic (donor days are its training days).
5. Hourly data cannot measure the client's 30-minute rule; 2 hours above 41F is used. Thresholds and levels need client confirmation.
6. The current forecast (`forecast.py`) uses observed outdoor temperature as a stand-in for a weather forecast; for engine rooms
   "copy yesterday" is as good. The Phase 3 quantile forecast uses only a fair stand-in, and a perfect weather forecast would
   improve it by at most 0.02 MAE.
7. Ammonia rules A1-A3 and A7 raise nothing on this history (no reading reaches 25 ppm; the 272 ppm June 9 leak is only in
   the review text, and the detector log has no June rows). They are tested properly only with the Phase 2 simulator.
8. A5 needs a known receiver point: only Plant A's HPR V1 is identified (see open questions).
9. Operations-record alerts are facts, not predictions, so they are reported apart from detections and never called false.
10. The reviewer items were encoded by hand from the six review documents (`reviews/reviewer_items.csv`); they are labels for
    the comparison only. The review documents themselves are read from the raw client folder and are not in the repo.
11. Real June has no operator notes, so the rebuilt reviews' timelines come from controller data only.
12. Standing items now count days with data, so the "previous 7 data days" can reach back weeks (for 06-25: back to late May,
    which is simulated). "Getting worse" compares with the worst of those days, so a jump against yesterday alone (06-02 A) is
    not enough.
13. The floor console's server is Flask's development server on 127.0.0.1 with no login: fine for one machine, not for a
    plant network. Re-run works only for the latest night; correcting an earlier night needs a new working folder with
    `--init`. The checklists are drafts until the site confirms them.

## Findings for the client
1. Plant B C-02 oil filter differential kept rising after the 08-24 oil-filter PM (WO-26244, recorded as completed).
   Controller, median of C-02's running hours: 1.4 psid in April-May (sigma 0.15), 3.75 on 08-17, 4.3 on 08-23, 4.4 on 08-24,
   4.75 on 08-28, 5.4 on 09-01, 7.4 on 09-15, 9.9 on 09-30. Handheld field rounds: 4.0-4.3 on 08-20..08-23, then on C-02's next
   run 5.5-5.8 (08-31), 6.1-6.8 (09-04..09-06), 7.2-8.5 (09-14..09-18), 9.0-10.1 (09-28..09-30); readings of 0 are lag weeks
   with C-02 idle. A new filter should read about 1.4 psid. C-02 oil pump pressure is about 2.5 psi lower than normal for
   its discharge pressure in September. Either the filter was not changed, or something is loading the filter quickly
   (oil breakdown, contamination). The compressor rule raises it on 08-05 (Watch). It is not in the answer key, so it is
   scored as a false alert.

## Open questions for the client
1. Does Plant B have a high-pressure receiver? The asset register lists V-2 as the intercooler and V-4 as the recirculator, and
   no receiver. If there is one, can its level be exported? Without it rule A5 "possible ammonia loss" cannot run at Plant B.
   Plant C exports no vessel levels.
2. Plant B warm frozen deliveries: 43 frozen loads (-10F reefers) arrived above 10F in August-September and were accepted, across
   nine carriers (median frozen-load temperature about -2F before August, about +14F after). Is this a receiving-probe or
   recording issue, a dock problem, or a real cold-chain break? It is not in the answer key.
3. Plant A UC-6 Ready To Eat runs about 5.6F above its 35F setpoint every month (day average about 40.6F), like E11 Pre-Weigh.
   Is the setpoint wrong, or is this a chronic fault? (Also: UC-28 RET Packout reads about 26F above its 45F setpoint, and UC-26
   C. Temp. Rm about 6F above in June; the reviewer calls UC-28's setpoint "aspirational".)
4. Should operations exceptions (warm deliveries, long door openings) page anyone, or only appear in the daily review?
5. Is a defrost schedule available? It would explain or rule out events like Plant C bulk coolers at 22:00 on 08-23.
6. Is there a production schedule for June (spirals and the blast freezer cannot be judged without one)?
7. Which rooms count as food-safety rooms (41F rule)? Today only the coolers listed in detect.py COLD are. Should Plant C's
   protein rooms and Plant B's cook rooms count, and with what limit or setpoint? (Protein Room Front reached 77.1F on 06-04.)
8. Engine-room escalation temperature: we raise an engine-room alert to Attention at 95F. The reviewer flagged Plant B at 86F
   average (peak 88.5F, setpoint 74F) on 06-30 as Attention. What temperature should escalate (absolute, or degrees above setpoint
   or outdoor temperature)?
9. Are Bulk Cooler 1 and Bulk Cooler 2 at Plant C one room (two probes or a shared coil)? They read almost the same every hour; if
   they are one room, two of them above 41F should not count as "2 rooms".
10. Compressor trip that lasts less than two hourly rows (E14): keep it Critical on one row (current), or require 2 hours?
11. Plant B C-02 oil filter (finding 1): was the filter actually changed on 08-24, and is there an oil problem on C-02?
