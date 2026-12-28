# Two Hand Tide Clock (Gullane and North Berwick)

A full-screen tide clock for an old iPad (Safari 16), based on Leith harmonic constants (TICON-4)
with Fidra secondary-port differences. It shows a Sun hand (S2) and Moon hand (M2), the predicted
tide, live air-pressure correction, and a **traffic light** for each location.

Live page: https://charlie001002.github.io/tide-clock/

## Traffic lights

| Light | When |
|---|---|
| Red | A tracked overflow is in a **high-risk** spill now, or a Met Office warning for the area is in force |
| Amber | A tracked overflow is in a **low-risk** spill now, or a high-risk spill ended within the amber wait (48 h), or wave height or swell is above 1.0 m now or in the next 3 h |
| Yellow | A low-risk spill ended within the yellow wait (24 h) |
| Green | All clear |
| Grey | No data |

Spill tide risk: each spill (start to end, or start to now) is **high risk** if any part of it falls in its outflow's
high-risk window, otherwise low risk. Tide times come from the clock's own Leith engine for that location.
- Gullane, and North Berwick outflows west of West Beach: from 2 h before high water until low water.
- North Berwick outflows east of West Beach: from 2 h before low water until high water.

The 2 h is the "High-water lead" setting. Which side each North Berwick overflow is on is the `SPILL_SIDE` table near
the top of the script in `index.html` (others are placed by longitude). Risk uses tide timing only; wind and spill size still matter.

A dashed ring means some data is missing or stale. Tap a light for the detail page.

Tracked overflows (editable in Settings):
- Gullane: GULLANE WWTW CSO (Firth of Forth). Gullane Loan Cottage CSO is not tracked: it discharges to the Peffer Burn.
- North Berwick: NORTH BERWICK WESTER DUNES WWPS CSO; NORTH BERWICK, FIDRA SPS CSO; NORTH BERWICK, 1 MELBOURNE ROAD CSO; NORTH BERWICK, TANTALLON TERRACE CSO.

This shows overflow events, not a bathing-water quality reading.

## Settings

The ⚙ button opens Settings: thresholds (amber wait, yellow wait, high-water lead), which warnings count, tracked overflows, chart level
markers (label, height, location), location coordinates, tide offsets, refresh intervals and the
status URL. They are saved in the browser's localStorage on that device, with "Reset to defaults".
The defaults live in the `DEFAULTS` object near the top of the script in `index.html`.

## Data

| Source | How |
|---|---|
| Scottish Water near-real-time overflows (`api.scottishwater.co.uk/overflow-event-monitoring/v1/near-real-time`) | No CORS, so fetched hourly by the workflow into `status.json` |
| Met Office warnings RSS, Dumfries, Galloway, Lothian & Borders (`.../WarningsRSS/Region/dg`) | No CORS, so fetched hourly by the workflow into `status.json` |
| Open-Meteo Marine (wave and swell) | Fetched directly by the page |
| Open-Meteo (air pressure) | Fetched directly by the page |

## Files

- `index.html`: the whole page (single file, no external libraries)
- `status.json`: written by the workflow; schema in `status.schema.json`. Each overflow has `events` (spills ongoing or ended in the last 72 h), built from the feed's current and previous event merged with the previous `status.json`; the page still works with an older file without it
- `scripts/fetch_status.py`: standard-library Python that builds `status.json`. Keeps the tracked assets, every East Lothian asset and anything within 25 km
- `.github/workflows/update-status.yml`: hourly cron (and manual "Run workflow"); commits `status.json` only when the data changed

## Notes

- GitHub pauses scheduled workflows in a public repo after 60 days without repository activity.
  The hourly commits normally count as activity; if it ever stops, open Actions and re-enable it.
- To run locally: `python3 scripts/fetch_status.py status.json`
- Approximate: check an official tide table before swimming or boating.

## v2: Swim / Kayak (v2.html)
`v2.html` is a copy of `index.html` with a Sea Kayak mode (kayak button at top right, or Settings → Kayak settings).
`index.html` is unchanged. Kayak mode adds tidal stream estimates (no live feed), wind and gusts with the offshore
component, wind against tide, waves and swell with period, visibility and haar risk, daylight, sea temperature,
launch notes, an island crossing planner and the Met Office inshore waters forecast (`inshore` in status.json).
Limits come from a Lothian Sea Kayak Club grade preset (Pathway, A, B, C, Custom). Wind limits follow LSKC's
Beaufort figures; the rest are estimates, not club rules. The trip leader's judgement always overrides the app.
