# Cold Chain Monitor: static website

The prototype screens in `../cold_chain_monitor/` run only inside the claude.ai Design canvas. This folder turns them into
an ordinary static website that any web host can serve: plain HTML pages, one JavaScript file and one JSON data file.
No server code, no build tools, no external libraries.

| File | What it is |
|---|---|
| `build_static.py` | Builds the site into `dist/` from `../cold_chain_monitor/*.dc.html` and the model's data file |
| `dc-lite.js` | A small runtime (no dependencies) that renders the screens' templates and runs their logic in the browser |
| `dist/` | The built site (not committed): `index.html`, seven pages, `dc-lite.js`, `data/dashboard_feed.json` |

## Build
From the repo root, after `02_modeling/system/run_all.py` has written `02_modeling/system/outputs/dashboard_feed.json`:
```bash
python 03_frontend_design/prototypes/static_site/build_static.py
```
The pages are the canvas screens unchanged, except that the data is read from `data/dashboard_feed.json` and links point
to the `.html` pages: `overview.html`, `alerts.html`, `data-health.html`, `alert-rules.html`, `maintenance.html`,
`notifications.html`, `badges.html`. `index.html` opens the Overview.

## Try it locally
```bash
cd 03_frontend_design/prototypes/static_site/dist && python -m http.server 8000
```
Then open http://localhost:8000. Serve it over http(s): opening the pages straight from disk (`file://`) blocks the data
request in most browsers.

## Host it
Upload the contents of `dist/` as they are, keeping `data/` next to the pages.
- The pages load the Inter font from Google Fonts; without it they fall back to the system font.
- The data file is about 6 MB (about 1.3 MB with gzip, which most hosts apply).
- The data is the client's: put access control in front of the site.
- To refresh: rerun the model, rebuild, upload again. The pages need no change.

## Checked
Built and tested in headless Chromium: every page loads its data with no console errors; date change, plant and category
tabs, heat-map hover, sensor history, alert filters and selection, and typing in the Notifications forms work; no page
scrolls sideways at phone width (390 px).

## Hosting on Contextual (feed served from GitHub)
Contextual's flow save limit (HTTP 413) does not allow the 6 MB feed inside a flow. The feed is therefore committed at
`feed/dashboard_feed.json` and the flow's `GET /cold-chain/data/dashboard_feed.json` route answers with a 302 redirect to
its raw GitHub address, pinned to a commit. The browser follows the redirect (GitHub allows cross-origin reads), so the
pages are unchanged. This file is public: anyone can download it, and it stays in the repository history.
To refresh the snapshot: rebuild the feed, commit it here, and point the redirect at the new commit.
