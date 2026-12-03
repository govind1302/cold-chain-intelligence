# Cold Chain Monitor prototype

A copy of the design prototype that lives on the claude.ai Design canvas **"Cold Chain Monitor Prototype"** (ask the team
for the link; it is shared inside the organization and is not written here because this repository is public).
The canvas is the working version. This folder is a versioned copy so the screens can be reviewed in pull requests.

The screens show the team model's results (`02_modeling/system`, models v3.3 candidate). They compute no alert themselves.

| File | Screen |
|---|---|
| `Dashboard.dc.html` | S1 · Overview: plant cards, hour-by-hour grid per sensor against its expected range, the model's verdict per sensor, history and 72-hour forecast, energy, doors, alarms, ammonia, handheld rounds |
| `Alerts.dc.html` | S4 + S5 · Alert inbox and detail: the model's alerts with level, status (new, getting worse, standing item, explained), evidence chart, what to check, related records |
| `AlertRules.dc.html` | S10 · Alert rules: the model's rules and settings, read-only |
| `DataHealth.dc.html` | S7 · Data health: exports received, sensor faults from the cleaning flags |
| `Maintenance.dc.html` | S8 · Maintenance windows (design proposal; the model does not read these yet) |
| `Notifications.dc.html` | S9 · Notification settings: roster, routing by level, message templates |
| `Badges.dc.html` | The level and status badges (Critical, Attention, Watch, Standing, Explained, Healthy, Data issue) |
| `canvas.json` | The canvas index: where each screen sits, titles and notes |

## These files only run inside the canvas
They are Design Component files (`.dc.html`), not standalone web pages:
- each one loads the canvas runtime (`support.js`), which is not in this folder;
- the screens read one data file, `dashboard_feed.json`, from the canvas's own file storage (the `/_blob/<id>` address in
  each screen's `fetch`).

Opening a file in a browser from here shows the markup but no data. To try the prototype, open the canvas.
To host it anywhere else, build the static website in [`../static_site/`](../static_site/README.md): the same screens as plain HTML pages.

## Refreshing the data
1. Rebuild the data file from the repo: `cd 02_modeling/system && python run_all.py` (or, after a run,
   `python export_dashboard_feed.py`). It writes `outputs/dashboard_feed.json` (about 6 MB, not committed).
2. Upload that file to the canvas's file storage. That gives it a new `/_blob/<id>` address.
3. Replace the old address in the `fetch` line of Dashboard, Alerts, AlertRules, DataHealth, Maintenance and Notifications,
   publish the canvas, then copy the changed files back here.

`python export_dashboard_feed.py --check <earlier feed file>` compares the readings and records with an earlier data file.
