# Cold Chain Intelligence: how the system works

Summary as of 2026-11-28 (frozen rules v3.2, Phase 6). Methods, parameters and full results: `MODEL_CARD.md`; commands:
`README.md`.

## The problem
The client (anonymised as Harbor Table Foods) runs three plants cooled by ammonia refrigeration. Every night, each plant's
controller exports a day of hourly readings. Today a person reads those exports and writes a daily ammonia system review,
so problems are often found after they've happened:
- cold rooms above the 41°F food-safety limit
- a compressor that tripped
- a slow ammonia leak
- a gas detector that's overdue for calibration

Our system reads each night's data automatically and flags real problems the next morning, each with a level of urgency.
It stays quiet about broken sensors, data gaps and normal operation, and it forecasts the next three days.

## Data and honest testing
- **Data:** 113 sensors across three plants, hourly, April–September 2026. June is real data; the other months are
  simulated by the client.
- **Splits:** the models learn on April–May, are checked on real June, and are tested on July–September. Every day is
  judged using only earlier days.
- **Answer key:** the 26 known events and the maintenance records (work orders, alarm history, shift log, field rounds)
  are used only for scoring, never as model inputs.
- **Test bench:** a simulator injects faults the models have never seen. One run was blind: the answers were stored
  outside the project until it had been scored.
- **Frozen rules:** the detection rules are frozen as version v3.2, with fingerprints on the 11 files that decide alerts.
  Any change needs approval and a new version number.

## End to end: what happens each night
1. **Upload.** The night's export files, one per plant, go in through the Data screen, or are run from the client folder.
2. **Intake.** Each file is read with the team's parser and cleaned with the team's rules, plus a new general check for
   exports filled with zeros. It is also checked for missing reports, unknown sensors and wrong dates, then added to the
   working dataset.
3. **Normal.** For each sensor and hour, the system works out what's normal: the median and spread of recent days,
   separately for weekdays and weekends, adjusted for outdoor temperature. It never learns from abnormal hours.
4. **Detection.** The frozen rules compare the night with that normal and with fixed limits such as 41°F.
5. **Context.** An alert is marked as explained by a sanitation window, a delivery or planned work. A problem that
   repeats becomes a standing item instead of paging again, and re-notifies only if it's getting worse.
6. **Forecast.** Every sensor gets a 24-, 48- and 72-hour forecast with a likely range.
7. **Outputs.** A morning package (summary, alerts, data health, forecast) and one data file per day, which both
   consoles read.
8. **People act.** Floor staff work through To do and mark alerts; analysts look into the why.

A night takes about a minute.

## The models
| Model | What it catches | Level |
|---|---|---|
| Sudden change | A reading far outside its normal range, big enough and lasting 2–3 hours | Keep an eye on it; engine room at 95°F or above: Today, this shift |
| Food safety | A cold room above 41°F for 2+ hours | Today, this shift |
| Receiver nearly empty | Plant A receiver at 1% or less for 2 hours in the daytime | Act now |
| Compressor trip, no backup | Plant B: a running compressor stops and the load isn't picked up | Act now |
| Several readings at once | 3+ sensors off normal together; 2+ cold rooms above 41°F raises it | Keep an eye on it / Today, this shift |
| Slow faults | A nightly temperature spike growing, or a slow drift from the April–May normal | Keep an eye on it |
| Compressor health | Plant B: each compressor against its own normal *for the same load* (power, oil pressure, oil filter, oil temperatures) | Keep an eye on it |
| Ammonia safety | Readings at warning, alarm or dangerous levels; small readings becoming more frequent; possible ammonia loss; detectors overdue for calibration; a compressor trip with ammonia nearby | Keep an eye on it up to Act now |
| Setpoint offset | A room averaging 5°F+ above its own setpoint | Keep an eye on it |
| Operations | Warm deliveries, dock doors open over 45 minutes; missing reports become data-health notices | Today, this shift / Keep an eye on it |
| Forecast | Quantile gradient boosting with P10/P50/P90. Each sensor group uses whichever method was most accurate over the last 14 days, and its range is recalibrated to aim for 80% coverage | Not an alert |

The client's levels and the console's plain labels: Critical = Act now, Attention = Today, this shift, Watch = Keep an
eye on it, Healthy = All good.

## Results
**Detection**

| What we measured | Result | Target |
|---|---|---|
| Known real problems caught | 17 of 17 | 80%+ |
| June 9 (receiver empty and compressor trip) | Act now, same day | Same day |
| 2:45 am freezer trend | Flagged on day 1 | By day 2 |
| Cases that must not alert (broken sensors, gaps, planned work, compressor rotation) | 0 wrong alerts in all 8 | 0 |
| False alerts per plant per week, Jul–Sep | A 1.4, B 0.4, C 1.2 | 2 or fewer |
| False alerts on real June | 24 (baseline 31) | Lower is better |

**Against the client's six real June reviews**
- 76 of the reviewers' 98 items are also shown by us.
- 34 of our 36 notifying alerts on review days were also flagged by the reviewer.
- 1,006 numbers in our rebuilt reviews were traced back to a source row, all matching.

**Test bench**
- First blind run: 27 of 30 injected faults caught; 16 of 18 must-not faults raised no wrong alert.
- After the zero-fill check: 0 of 18 must-not faults raise a wrong alert.

**Forecast**

| Data | Accuracy vs rolling normal | Likely-range coverage (target 80%) |
|---|---|---|
| Jul–Sep | 16–19% better (39–54% better than copying yesterday) | 81–82% |
| Real June | Level to 4% worse | 53–55% |
| Test bench | 14–16% better | 80% |

**Pipeline**
- The intake reproduces the team's cleaned data exactly on 24 test nights.
- The zero-fill check flags only the one known bad file out of 511.
- Replaying nights one by one gives the same alerts as the full batch run.
- The console's end-to-end test checked 274 screens and 73,635 numbers on screen with no errors.

**Findings for the client**
- **Plant B C-02 oil filter:** the filter pressure kept rising after the 24 Aug filter change.
- **Warm frozen deliveries at Plant B:** 43 frozen loads arrived above 10°F from August.
- **Plant A UC-6:** runs about 5.6°F above its setpoint every month.

## The two interfaces
Both read the same day files from the same models. They're built for different people.

### Floor console: http://127.0.0.1:8050
For floor staff, shift supervisors and refrigeration technicians. Phone first, in plain words. Levels always appear as
colour, an icon and a word: Act now, Today this shift, Keep an eye on it, All good.
- **Today:** a red banner for anything to act on now, a tile per plant with its status and counts, an ammonia safety
  line, and the cold rooms forecast above 41°F tomorrow.
- **To do:** alert cards sorted by urgency, each with a plain title, the room, the time and one line such as
  "48.2°F, normally 36.2°F". They're grouped as New today, Already known and Done.
- **Alert:** one chart of the sensor against its normal range, three steps to check, and the buttons I'm on it / Fixed /
  False alarm with an optional note. Updates are saved on the server, so they survive a refresh. "More details" holds the
  evidence and the technical numbers.
- **Rooms:** every sensor with its latest reading and status. Tap one for today against normal plus the 72-hour
  forecast. The gas detectors are listed with their calibration dates.
- **Data (admins):** upload a night, see each plant's reports as received, missing or couldn't be read, see the last
  run, and re-run the latest night.
- **Printable daily summary.**

### Analyst console: http://127.0.0.1:8050/analyst.html
For engineers, quality leads, the person who writes the daily review, and our team. Desktop layout, technical detail,
and any day from April to September (June 9 is the best demo).
- **Overview:** a 24-hour strip per plant showing when alerts happened.
- **Alerts:** evidence with numbers and z-scores, a chart, and what to check.
- **Plants:** every sensor against its expected band, plus the forecast.
- **Daily review:** a draft review built only from the alert numbers.
- **Data health.**

Acknowledgements here stay in the browser tab only.

In a demo, lead with the floor console as the product; switch to the analyst console when someone asks how the system
decides.

## How to run it
Double-click `start_console.command` in `02_modeling/system`, and it opens http://127.0.0.1:8050.
`stop_console.command` stops it.

## Limits to say out loud
- **July–September is simulated,** and the rules were refined after seeing it, so those numbers are optimistic. Real
  June is noisier.
- **Slow faults are caught late:** the freezer drift took 38 days.
- **The compressor model is indirect:** it catches the C-1 oil problem through the oil separator temperature, not the oil
  pressure, and doesn't judge real June.
- **The client's 30-minute rule can't be measured** in hourly data; we use 2 hours.
- **The ammonia alarm rules have never fired:** no logged reading reached 25 ppm.
- **The client still has to confirm** the thresholds, response times, food-safety rooms and the console's three-step
  checklists.
- **It's a local prototype,** with no login.
