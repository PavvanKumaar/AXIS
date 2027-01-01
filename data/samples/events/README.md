# Event samples

Offline bodies for `axis-pipeline ingest --source events --sample` and the event tests.
**The events are synthetic.** Nothing here happened. The IDs, places, headlines and news
domains are made up, apart from `openpr.com`, which is real and is used only to test the
block list. Nothing in the product may quote these samples. The field names, types and
time formats follow the real GDACS, USGS and GDELT responses seen in the live checks
(`docs/events-sources.md`).

## Layout: two fetches

A scheduled run lands one body per call. To show how the pipeline handles updates, the
samples hold two fetches, 6 hours apart:

| File | Served for |
| --- | --- |
| `fetch1/gdacs.geojson`, `fetch2/gdacs.geojson` | GDACS `geteventlist/SEARCH`, page 1 (page 2 answers 204) |
| `fetch1/usgs.geojson`, `fetch2/usgs.geojson` | USGS FDSN `query` |
| `fetch1/gdelt_oils.json`, `fetch1/gdelt_chips.json` | GDELT DOC artlist for the queries `oils` and `chips` in `config/events.yaml` |

In sample mode each event fetcher runs twice: fetch 1 at the run time minus 6 hours, then
fetch 2 at the run time (`pipeline/ingest/samples.py`, `ingest/run.py`). So fetch 2's
windows start from fetch 1's manifest entries, as they would in a scheduled run. A GDELT
query that has no file gets `{}`, which is GDELT's empty answer. That covers `pharma` and
`shipping`, and every query in fetch 2. Canned Groq answers will come with the extractor
(task 2.2).

## GDACS

| Record | Fetch | What it tests (spec scenario) |
| --- | --- | --- |
| Tropical cyclone 1009001 (Bangladesh, Myanmar), episode 2, Orange | 1 | Green alerts included: all three levels are requested and returned. |
| The same cyclone, episode 3, Red, with a later `todate` | 2 | Episode update fetched again: a new file lands and fetch 1's file is unchanged. Dedup keeps the newest episode (high). |
| Earthquake 1009002 (Taiwan), Orange, M6.9 | 1 and 2 | Matches the USGS mainshock (below) within 100 km and 72 h. It comes back unchanged in fetch 2, so a rebuild must not create a second event. |
| Flood 1009003 (Malaysia), Green | 1 | Green alerts included. Severity low. |

## USGS

| Record | Fetch | What it tests |
| --- | --- | --- |
| `us7000s001`, M6.9, "28 km E of Hualien City, Taiwan", PAGER orange | 1 | The mainshock. It merges with GDACS 1009002. Severity comes from PAGER (high). |
| `us7000s002`, M5.4, 35 km E of Hualien City, no PAGER alert | 1 | The aftershock. It is also within the limits of the GDACS quake, but the mainshock is closer, so only one USGS quake joins it ("at most one native event per source"). Severity comes from magnitude (low). |
| `ak0260s003`, M6.1, "95 km SSE of Sand Point, Alaska", automatic | 1 | A quake whose preferred id changes. The country comes from the alias Alaska → USA. |
| `us7000s003`, M6.2, ids `,ak0260s003,us7000s003,`, a later `updated` | 2 | Revised quake fetched: the same quake, revised, under its new preferred id. The shared `ids` value joins it to `ak0260s003`. |
| `us7000s004`, M5.0, "northern Mid-Atlantic Ridge" | 1 | An open-ocean quake: the place has no comma and matches no country, so `country_unresolved` is set. |

All magnitudes are 4.5 or more. The request asks USGS for `minmagnitude=4.5`, so smaller
quakes are never returned ("Small quakes left out" is tested on the request in `test_usgs.py`).

## GDELT

Run through the pre-filter, fetch 1 keeps 7 articles and drops 4 (`test_event_samples.py`):

| Headline (query) | Seen (UTC) | Pre-filter |
| --- | --- | --- |
| Indonesia announces palm oil export ban from December 29, on examplenews.com (oils) | 2026-12-28 08:00 | Kept: export ban, oils, IDN. The policy event opens as announced. |
| The same headline on exampletimes.com (oils) | 09:00 | Dropped, `duplicate_headline`: Syndicated copy dropped. |
| The same article again, with no `www.`, a trailing slash and `?utm_source=feed` (oils) | 10:00 | Dropped, `duplicate_url`: the URL normalises to the first one. |
| Tariff talks stall over car parts (oils) | 2026-12-28 20:00 | Dropped, `no_commodity_or_country`: Off-topic headline dropped. |
| Indonesia's palm oil export ban takes effect (oils) | 2026-12-29 08:00 | Kept. The same policy event becomes effective. |
| Port strike in Malaysia delays palm oil shipments (oils) | 12:00 | Kept: strike, oils, MYS (an "other news" event). |
| Palm oil shortage looms, market report says, on openpr.com (oils) | 15:00 | Dropped, `blocked_domain`. |
| Indonesia lifts palm oil export ban (oils) | 2026-12-30 09:00 | Kept. It closes the policy event. |
| China announces export controls on semiconductor materials (chips) | 2026-12-29 03:00 | Kept: export controls, chips, CHN. |
| Taiwan earthquake halts chip lines, shortage feared (chips) | 20:00 | Kept by the keywords. The extractor should mark it not relevant, because the quake comes from GDACS and USGS (Earthquake headline). |
| United States raises tariff on memory chips (chips) | 2026-12-30 06:00 | Kept: tariff, chips, USA. |

Only the six artlist fields are used. Each body also carries `url_mobile` and `socialimage`,
as the real artlist does, and no article text.
