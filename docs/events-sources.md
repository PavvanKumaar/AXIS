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

## GDELT DOC 2.0 `artlist`

Checked 2026-12-30 to 2027-01-01 against `https://api.gdeltproject.org/api/v2/doc/doc`.

- **Body.** `{"articles": [...]}`; each article has `url`, `url_mobile`, `title`, `seendate`
  (`20261230T150000Z`), `socialimage`, `domain`, `language` and `sourcecountry`, and no text.
  No results is `{}`.
- **Errors are plain text**, some with HTTP 200, so the JSON check catches them:
  - `Your query was too short or too long.` (HTTP 200) for a 362-character query. Queries of
    116–160 characters were accepted, so the configured queries stay at or under 160.
  - `Please limit requests to one every 5 seconds ...` (HTTP 429, no `Retry-After`).
- **Rate limit.** Much stricter than the documented one request every 5 seconds. From this
  machine, about one request in 3 to 8 was answered, roughly one answer every 5–13 minutes,
  whatever the spacing (12 s, 60 s or 90 s), and it was the same two days after the first
  checks. One query failed after 8 tries over 15 minutes. So calls are 60 seconds apart,
  retries wait 60, 120 and 240 seconds, and each query keeps its own window, so a failed
  query catches up on its next success. GitHub's runners use other addresses and may fare
  better; the scheduled workflow will show it.
- **Languages.** Without `sourcelang:english`, about half the results were in other
  languages (37 of 70 chip results were Chinese), which the English keywords drop anyway.
  The queries therefore ask for English sources only.
- **Volume and the pre-filter, 6-hour windows.**

  | Query (when) | Articles | Kept | Dropped |
  |---|---|---|---|
  | oils policy, all languages (2026-12-30) | 4 | 0 | 4 no disruption keyword |
  | pharma, all languages (2026-12-30) | 5 | 0 | 3 no disruption keyword, 2 no commodity or country |
  | chips, all languages (2026-12-30) | 70 | 1 | 69 no disruption keyword |
  | shipping, all languages (2026-12-30) | 45 | 6 | 26 no disruption keyword, 12 duplicate headline, 1 no commodity or country |
  | oils policy, English (2026-12-30) | 1 | 0 | 1 no disruption keyword |
  | oils supply, English (2026-12-30) | 0 | 0 | |
  | shipping, English (2027-01-01) | 34 | 15 | 9 no disruption keyword, 9 duplicate headline, 1 no commodity or country |

  No query came near the 250-record limit, and a run keeps a few dozen articles at most,
  far under the 300 cap. Most kept articles were general conflict news (strikes on Iran and
  Cuba), which passes on "strike" or "war" plus a country; the extractor marks those not
  relevant. The keywords were left as they are: the volume needs no cut, and narrowing
  "strike" would also drop port and labour strikes.
- **The four configured queries** (`oils`, `pharma`, `chips`, `shipping`) are built from the
  checked ones above: each is at most 160 characters and English only. Only `shipping` was
  run in its final form; the others were not run again, to stay clear of the rate limit.
