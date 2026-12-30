# Event sources: how the live APIs behave

Notes from live checks against the public APIs, kept so the fetchers' assumptions can be
re-checked. Each entry says when it was checked. Only public, unauthenticated GET requests
were made.

## GDACS `geteventlist/SEARCH`

Checked 2026-12-30 against `https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH`.

- **Body.** A GeoJSON `FeatureCollection` (`type`, `features`, `bbox`), `application/json`.
  Each feature's `properties` hold `eventtype`, `eventid`, `episodeid`, `alertlevel`
  (capitalised: `Green`, `Orange`, `Red`), `fromdate`, `todate`, `datemodified`, `iso3`,
  `country`, `affectedcountries` (a list of `iso2`, `iso3`, `countryname`) and `severitydata`.
- **Alert levels.** Without `alertlevel`, only orange and red events are returned (6 events
  for a 30-day range, against 1,220 with `alertlevel=green;orange;red`). The fetcher always
  sends all three.
- **Page size.** Fixed at 100 features. `pagesize` and `limit` are ignored.
- **Pagination.** `pagenumber`, starting at 1 (`0` returns the same page as `1`). The page
  after the last one answers HTTP 204 with an empty body. A 30-day range had 12 full pages and
  a 13th page of 20. Two events appeared on two pages, because the list shifted while it was
  being paged; the build keeps one record per event and episode, so this is harmless.
- **Date format.** `fromdate` and `todate` accept a date (`2026-11-30`) or a date and time
  (`2026-12-29T12:00:00`). The fetcher sends date and time in UTC.
- **What the range matches.** Every event whose `fromdate`–`todate` range overlaps the
  requested range, not only events that began in it. With a 1-day range, wildfires that began
  on 16 Dec were returned because their `todate` was 30 Dec; a 30-day range included droughts
  that began in 2025. A running event's `todate` moves forward with each episode, so the
  manifest window (last fetch minus 6 hours) picks up new episodes of long events.
- **Size.** About 1.4 KB a feature. An 18-hour range held 22 events on one page; a 30-day
  range held 1,220 events, 13 pages and 1.7 MB. That is why GDACS uses the last-fetch window
  rather than asking for 30 days every run, with 30 days only on the first run.
- **Encoding.** The `;` separators may be percent-encoded (`%3B`), as httpx sends them.

## USGS FDSN event service

Checked 2026-12-30 against `https://earthquake.usgs.gov/fdsnws/event/1/query`.

- With `format=geojson`, a window with no quakes answers HTTP 200 with a `FeatureCollection`
  whose `features` list is empty, so a quiet window is landed.
- The service searches events from the last 30 days unless `starttime` is given, so
  `updatedafter` finds revisions of quakes up to 30 days old.
