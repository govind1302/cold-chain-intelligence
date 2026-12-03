"""Build a plain static website from the Cold Chain Monitor prototype screens.

The screens in ../cold_chain_monitor/ are claude.ai Design canvas files: they need the canvas runtime and read their data
from the canvas's storage. This script turns each one into an ordinary HTML page that runs on any static web host:
  - the screen's template goes into <script type="text/x-dc-template"> and its logic stays in <script type="text/x-dc">;
    dc-lite.js (in this folder, no dependencies) renders them;
  - the data address becomes data/dashboard_feed.json, a file next to the pages;
  - links between screens point to the .html pages; index.html opens the Overview.
Nothing in the screens' layout, styles or logic changes.

Usage (from the repo root, after 02_modeling/system/run_all.py has written outputs/dashboard_feed.json):
    python 03_frontend_design/prototypes/static_site/build_static.py [--out DIR]
Default output: 03_frontend_design/prototypes/static_site/dist/ (not committed). Upload that folder as is.
Serve it over http(s); opening the pages straight from disk (file://) blocks the data request in most browsers.
"""
import argparse
import html
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "cold_chain_monitor"
FEED = HERE.parents[2] / "02_modeling" / "system" / "outputs" / "dashboard_feed.json"
PAGES = {  # canvas file -> page name and title
    "Dashboard.dc.html": ("overview.html", "Overview"),
    "Alerts.dc.html": ("alerts.html", "Alerts"),
    "DataHealth.dc.html": ("data-health.html", "Data health"),
    "AlertRules.dc.html": ("alert-rules.html", "Alert rules"),
    "Maintenance.dc.html": ("maintenance.html", "Maintenance windows"),
    "Notifications.dc.html": ("notifications.html", "Notifications"),
    "Badges.dc.html": ("badges.html", "Badges"),
}
BLOB = re.compile(r"/_blob/[0-9a-f]{32}")


def convert(src: str, title: str) -> str:
    tpl = re.search(r"<x-dc>(.*)</x-dc>", src, re.S)
    logic = re.search(r'<script type="text/x-dc" data-dc-script[^>]*>(.*?)</script>', src, re.S)
    if not tpl or not logic:
        raise SystemExit("not a Design Component file")
    template, code = tpl.group(1), logic.group(1)
    for dc, (page, _) in PAGES.items():
        template = template.replace(f'href="{dc}"', f'href="{page}"')
    code = BLOB.sub("data/dashboard_feed.json", code)
    if "</script" in template.lower() or "</script" in code.lower():
        raise SystemExit("a script end tag inside the template or logic")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · Cold Chain Monitor</title>
<script src="dc-lite.js" defer></script>
</head>
<body>
<div id="dc-root"></div>
<script type="text/x-dc-template">{template}</script>
<script type="text/x-dc">{code}</script>
</body>
</html>
"""


def build(out: Path):
    if out.exists():
        shutil.rmtree(out)
    (out / "data").mkdir(parents=True)
    for dc, (page, title) in PAGES.items():
        (out / page).write_text(convert((SRC / dc).read_text(encoding="utf-8"), title), encoding="utf-8")
    shutil.copy(HERE / "dc-lite.js", out / "dc-lite.js")
    (out / "index.html").write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Cold Chain Monitor</title>'
        '<meta http-equiv="refresh" content="0; url=overview.html"></head>'
        '<body><a href="overview.html">Open the Cold Chain Monitor</a></body></html>\n', encoding="utf-8")
    if FEED.exists():
        shutil.copy(FEED, out / "data" / "dashboard_feed.json")
        note = f"data/dashboard_feed.json copied from {FEED.relative_to(HERE.parents[2])}"
    else:
        note = "data/dashboard_feed.json MISSING: run 02_modeling/system/run_all.py first, then build again"
    print(f"built {len(PAGES)} pages into {out}; {note}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "dist"))
    build(Path(ap.parse_args().out))
