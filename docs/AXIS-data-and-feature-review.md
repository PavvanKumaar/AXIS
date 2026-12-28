# AXIS data sources and feature engineering review

20 December 2026 · Review of `7349f35` on `phase-2/exposure-metrics-databricks` · Suggestions for v1

**What AXIS can measure first** — For each watched product, estimate how much of India's historical import spending came from countries touched by a disruption. A buyer can use that number to decide which sourcing relationships to check. A national trade share alone cannot tell the buyer how much stock will be lost, which factory stopped, or how quickly another supplier can deliver.

**Three decisions before showing numbers to users**

1. Use one audited annual BACI release for the exposure baseline. Show recent Comtrade observations separately with coverage and release dates. The configured BACI release ends in 2023 even though the synthetic examples include 2024.
2. Preserve each revision before offering historical replay. A temporary test reproduced a later revision appearing in an earlier snapshot.
3. Label alerts as potential exposure and scenarios as conditional estimates. A single earthquake can generate many reports, a country can export several product grades, and export history says little about available capacity.

## 1. What exists today

I reviewed the 21 tracked Markdown files, including the [PRD](product/AXIS-PRD.md), [architecture](architecture/architecture.md), [design](design/design.md), [UI review](design/ui-direction.md), READMEs and both OpenSpec changes. I compared them with the configuration, fixtures, Python loaders, SQL, tests and CI. The uncommitted “Features” section of the [Phase 2 proposal](../openspec/changes/archive/2026-12-25-exposure-metrics-databricks/proposal.md) in the linked worktree `vibrant-hertz-caaa4e` supplies the 14 names below. That section is absent from the committed proposal at this revision. This review records the names independently so the distinction survives a branch change.

| Status | Evidence | What to rely on |
|---|---|---|
| Implemented and checked offline | [CLI](../pipeline/cli.py), [ingestion](../pipeline/ingest/run.py), [DuckDB runner](../pipeline/transforms/runner.py), [CI](../.github/workflows/ci.yml) | Raw files and a manifest, two dimensions, two trade fact tables and rejects. The tests use mocked HTTP and synthetic figures. Live format validation remains open in [Phase 1 task 5.3](../openspec/changes/foundations-trade-data/tasks.md). |
| Specified for Phase 2 | [Metric requirements](../openspec/changes/archive/2026-12-25-exposure-metrics-databricks/specs/exposure-metrics/spec.md), [design](../openspec/changes/archive/2026-12-25-exposure-metrics-databricks/design.md) and [tasks](../openspec/changes/archive/2026-12-25-exposure-metrics-databricks/tasks.md) | Seven annual exposure features. The [metrics package](../pipeline/metrics/__init__.py) is a placeholder. No gold SQL, metrics YAML, Spark runner, Databricks deployment or scheduled trade workflow exists in this revision. |
| Named for later phases | PRD F4–F11 and architecture §§4–5 | Seven match and alternative features still need definitions. Event extraction and deduplication feed them. The simulator calculates three outputs on demand. The [API](../api/README.md) and [web app](../web/README.md) are placeholders. |

The PRD's F1–F12 are product capabilities. The **14 gold features** are derived fields across three proposed tables. Normalised inputs, evidence metadata, model evaluation statistics and simulation outputs are tracked separately below. The v1 plan does not train a forecasting model.

## 2. Raw data and filters

### Trade inputs used by the pipeline

The two external trade providers have related origins. Countries report merchandise trade to UN Comtrade. CEPII reconciles exporter and importer reports, including adjustments for trade costs and reporter reliability, to construct BACI. Treat agreement as a consistency check with shared inputs. Differences can arise from valuation, revision and coverage. See [Gaulier & Zignago, CEPII working paper 2010-23](https://www.cepii.fr/PDF_PUB/wp/2010/wp2010-23.pdf#page=7) and the [UN Comtrade API reference](https://comtrade.un.org/en/api-docs).

| Input and grain | What enters AXIS | Filter, conversion and calculation enabled |
|---|---|---|
| CEPII BACI HS17 annual bilateral merchandise flows | [Configured ZIP](../config/sources.yaml) at `https://www.cepii.fr/DATA_DOWNLOAD/baci/data/BACI_HS17_{release}.zip`. Year files contain `t` year, `i` exporter, `j` importer, `k` HS6, `v` thousand USD, `q` tonnes. | [Extractor](../pipeline/ingest/baci.py) reads all matching year files. It keeps watched, zero-padded HS6 codes across **all** destinations. Multiply `v` by 1,000 and retain `q` in tonnes. India-bound flows supply the share denominator. Other destinations reveal historical export scale. |
| BACI reference files within that ZIP | `country_codes_*.csv` supplies numeric code, name and ISO3. `product_codes_HS17_*.csv` supplies code and official description. | Both providers use the BACI country lookup in silver. The last BACI run by run ID supplies the dimensions. A watched product without a description stops the build. Comtrade alone cannot build silver in a fresh lake. |
| UN Comtrade availability, reporter × month | [Fetcher](../pipeline/ingest/comtrade.py) calls `https://comtradeapi.un.org/data/v1/getDa/C/M/HS` with reporter `699` and `YYYYMM`. | Land the availability response. For the matching period take the latest `lastReleased` as release and publication time. If absent, skip the data call and retry the period on a later run. A missing release means unknown trade. |
| UN Comtrade monthly merchandise imports | `https://comtradeapi.un.org/data/v1/get/C/M/HS`. India reports imports, partner identifies origin for the AXIS join. Request mapped commodity codes, flow `M`, partner2 `0`, customs `C00`, transport mode `0`. The primary partner is left open. | Keep imports, map codes to HS17, read `primaryValue` in USD and divide `netWgt` kg by 1,000. The default request spans 12 months ending two months before the run. Availability can shorten actual coverage. These observations support recent checks, outside the annual baseline. |

**Release check.** [World Bank replication instructions, input 202501 HS17](https://reproducibility.worldbank.org/catalog/363) list 2017–2023. [CEPII release notes, figure 6](https://www.cepii.fr/DATA_DOWNLOAD/baci/doc/release_notes_202601.pdf#page=5) show 2024 in 202601. The configured `V202501` and its approximate `2025-01-15` date should stay distinct from an observed release timestamp. For the configured vintage use 2019–2023 as the final five-year window. To cover 2020–2024, verify a release containing 2024 and rebuild the entire window from that release. A year in a fixture filename proves only test coverage.

### Reference inputs and scope

| Repository input | Effect on calculations |
|---|---|
| [commodities.yaml](../config/commodities.yaml) | Twelve unique six-digit HS2017 identifiers in three groups. This list defines the instrument's coverage. A user watchlist should select results after national shares are computed. |
| [hs22_to_hs17.csv](../config/hs22_to_hs17.csv) | Twelve assumed identity mappings. The fetcher uses the reverse lookup to request HS2022 codes. SQL maps them back and aggregates within a run. Missing mappings can remove a code before the request. |
| [countries.csv](../config/countries.csv) | Eighteen ISO3 keys with regions and approximate centroids, attributed to Natural Earth in the [foundations design](../openspec/changes/foundations-trade-data/design.md). The left join preserves other countries with null coordinates. No site locations are available. |
| [aggregate_codes.csv](../config/aggregate_codes.csv) | Sixteen non-country codes, including World, regions and special categories. Excluding totals prevents counting both a whole and its parts. Preserve World separately for reconciliation. |
| [Sample data](../data/samples/README.md), [mock transport](../pipeline/ingest/samples.py) and [test builders](../pipeline/tests/helpers.py) | Synthetic annual 2020–2024 CSVs, supporting lookups and May–June 2023 monthly data and availability JSON. Only four product codes occur in the monthly sample. Additional tiny cases test errors. Use these for arithmetic and regression tests only. |

| Group | Watched HS6 codes and short descriptions | Interpretation limit |
|---|---|---|
| Edible oils | `151110` crude palm, `151190` other palm and fractions, `150710` crude soybean, `151211` crude sunflower or safflower | The last code includes safflower. For an HS4 palm view, sum values for the covered subheadings by country before recomputing shares and HHI. |
| Pharma ingredients | `294110` penicillins and derivatives, `294190` other antibiotics, `292429` other cyclic amides, `291639` other aromatic monocarboxylic acids and derivatives | Broad chemical classes cannot identify individual drugs, purity or approved manufacturing sources. Avoid a paracetamol or ibuprofen dependence claim from a whole HS6 line. |
| Semiconductors | `854231` processors/controllers, `854232` memories, `854239` other ICs, `854129` other non-photosensitive transistors | Dollar mix reflects product quality and price. Shipping weight cannot measure interchangeable chips, process nodes or fab capacity. |

I searched the [WCO change table](https://www.wcoomd.org/-/media/wco/public/global/pdf/topics/nomenclature/instruments-and-tools/hs-nomenclature-2022/table-i_en.pdf?la=en) for all twelve dotted codes and found no direct matches. That is consistent with the assumed mappings. The [WCO explanatory notes](https://www.wcoomd.org/en/topics/nomenclature/instrument-and-tools/hs-nomenclature-2022-edition/correlation-tables-hs-2017-2022.aspx) describe exceptions. Check the returned classification and national treatment by year. For example, [India's DGFT Notification 40/2024-25, Annexure I](https://apeda.gov.in/sites/default/files/dgft_notifications/Notification_No_40_2024_25.pdf#page=2) lists paracetamol under `29242980` and deletes `29222933`. A change in recorded product mix can masquerade as growth.

### How raw observations become usable features

1. [Bronze storage](../pipeline/ingest/bronze.py) records the source, path, run ID, UTC fetch time, release where available, URL/query, byte count and checksum in `_manifest.jsonl`. The ZIP and JSON retain evidence that the narrower silver schema discards.
2. [Country](../pipeline/transforms/sql/dim_country.sql) and [commodity](../pipeline/transforms/sql/dim_commodity.sql) dimensions establish common keys, descriptions and groups. Check numeric codes against each provider's own reference before a live join. The sample maps `490` (“Other Asia, nes”) to `TWN`. Preserve that source label and verify the mapping before a Taiwan-specific alert.
3. [Typing and validation](../pipeline/transforms/sql/trade_typed.sql) derive direction, standard units, year or month, first day of period and timestamps. The [reject report](../pipeline/transforms/sql/rejects.sql) records the first applicable reason in order — bad period, aggregate partner, unknown country, unknown commodity, missing value, negative value, negative quantity. Missing or unparseable weights can survive as null. A sum with some weights missing can silently understate volume.
4. [Routing](../pipeline/transforms/sql/trade_incoming.sql) sums valid rows within run by source, exporter, importer, HS6 and period with release metadata. India imports go to `fact_trade`. Other valid watched BACI destinations go to `fact_export_supply`. The latter excludes India-bound exports. A country absent from that table may still supply India.
5. [Merge](../pipeline/transforms/sql/merge_trade.sql) keeps the latest publication then run for a given source, exporter, importer, code and period. It retains the earliest ingestion time of the key. Annual and monthly rows remain separate. For a release-wide comparison, check for keys carried over from an older release when a newer release omits them.

### Later data sources and dependencies

The [architecture](architecture/architecture.md) proposes six-hour event collection. None of the feeds below has an active fetcher at the reviewed commit.

| Planned input | What to retain or derive | Limitation and use |
|---|---|---|
| [GDACS hazard alerts](https://www.gdacs.org/documents/2025/GDACS_MHEWS_guide.pdf#page=8) | Event and episode IDs, hazard type, area, dates, alert level and bulletin URL | Humanitarian impact helps prioritise review. It does not quantify lost output. |
| [USGS earthquake GeoJSON](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php) | ID, origin time, update time, coordinates, depth, magnitude, status and URL. Architecture proposes M4.5+. | Link revisions by ID. Magnitude is a physical measure. Local shaking and facility exposure require other evidence. |
| [GDELT news discovery](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) and underlying publishers | Keywords, commodity/country and domain filters. Keep headline, URL, time, publication source, extracted type, affected place, commodity and status. | A publisher's location can differ from the affected country. Separate proposals, effective bans and lifted bans. Respect the PRD restriction on storing article text. |
| Extraction and evaluation | Groq, Gemini fallback, keyword and local Ollama baselines. Record model, prompt version, extraction time and source. About 200 hand-labelled articles are planned for F11. | Model outputs are interpretations of reports. Keep human labels separate. No labelled benchmark or measured precision/recall was present. |
| App and map inputs | User watchlist, scenario selections and digest settings. OpenFreeMap/OpenMapTiles and Natural Earth boundaries are proposed for display. | Preferences filter alerts. Basemaps cannot identify a production region. The repository lacks a versioned production-region, facility or shipping-route dataset. |

Databricks, GitHub Actions, Supabase and Resend are infrastructure. DGCI&S and ReliefWeb appear in mockup corrections only. NASA FIRMS, weather and shipping data are outside the PRD's v1 scope.

## 3. The fourteen proposed gold features

### Annual exposure · Phase 2 specification

For one HS6 product and year `y`, use valid annual BACI imports into India from one consistent vintage. Let `Vᵢ` be USD from exporter `i`, `T = Σ Vᵢ` over **all** eligible exporters, and `sᵢ = Vᵢ / T`. Compute before rounding, filtering a watchlist or collapsing small exporters into “Other”. If there are no imports, emit no shares. If every valid value is zero, flag the denominator and suppress the ratio.

| # | Field in `gold_exposure` | Calculation | Meaning and decision |
|---|---|---|---|
| 1 | `share` | `sᵢ`, fraction from 0 to 1 | The fraction of Indian import spending associated with this source. It scales event matches and conditional cuts. Domestic production and individual purchase orders are outside the denominator. |
| 2 | `hhi` | `Σ sᵢ²` once per HS6-year | Squaring gives large suppliers extra weight. Equal shares across n countries give `1/n`, one supplier gives 1. If repeated across exporter rows, read one value per product-year. Summing it across exporters is invalid. |
| 3 | `hhi_band` | Low below 0.15, moderate from 0.15 to below 0.25, high from 0.25 | A scanning aid. Show continuous HHI alongside the label so a small boundary crossing is visible. These cutoffs are defaults for evaluation. |
| 4 | `is_major_source` | `sᵢ ≥ 0.05` | Candidate for a country alert. Compare the full-precision share. A 4.99% supplier can still be important for an irreplaceable input. Keep smaller suppliers in HHI and preserve explicit watchlist matches separately. |
| 5 | `share_change_pp` | `100 × (sᵢ,y − sᵢ,y−4)` | Percentage-point shift in sourcing mix. A supplier can gain share when imports from others fall, even if its own sales shrink. Show the two endpoint values. |
| 6 | `value_cagr` | `(Vᵢ,y / Vᵢ,y−4)^(1/4) − 1` | Annualised nominal USD growth over four intervals. Price, exchange rates and product mix can move it. Suppress for missing or zero starting value. A genuine zero endpoint with positive start gives −100%. |
| 7 | `years_available` | Count distinct observed years for this exporter and HS6 in `[y−4,y]` | Exposes gaps. Both changes are null for a missing start. Use exact calendar endpoints, since four previous rows can span more than four years. Report incomplete intermediate years even when endpoints exist. |

**Threshold evidence.** The [OECD Supply Chain Resilience Review, chapter 3](https://www.oecd.org/en/publications/oecd-supply-chain-resilience-review_94e3a8ea-en/full-report/understanding-trade-dependency-and-the-impacts-of-disruptions_b1b5743d.html) uses squared trade shares and an illustrative 0.20 threshold, and cautions against universal cutoffs. The 0.15 and 0.25 breakpoints resemble the [2010 US merger guidelines, §5.3](https://www.justice.gov/sites/default/files/atr/legacy/2010/08/19/hmg-2010.pdf#page=22) on a rescaled index. Those guidelines concerned firms and were [withdrawn in 2023](https://www.justice.gov/atr/horizontal-merger-guidelines-08192010). Treat the bands, 5% match threshold and five-year horizon as AXIS choices. Compare the number of products flagged at 0.15, 0.20 and 0.25, and the share of import value covered at 2%, 5% and 10% before settling defaults.

### Event matching · suggested definitions for Phase 6

Phase 3 would first create `fact_event` and `event_source`. Keep event type, affected countries, geometry, severity, confidence, status, first seen, last update and linked evidence. Distinguish confidence in extraction from physical severity and from exposure. The proposed same-type, 100 km, 72-hour rule can group reports for review. It can also combine distinct aftershocks or split a national policy reported from several cities. Match native IDs first, then compare location and time for hazards or jurisdiction, product and effective date for policy. Keep each source link.

| # | Field in `gold_event_match` | Suggested calculation and rationale |
|---|---|---|
| 8 | `exposed_share` | For one event and HS6, select the latest complete baseline available at the cutoff. Sum shares of the **distinct** qualifying exporters once. Show the baseline year, affected set and any share excluded by the reporting threshold. Multiple simultaneous alerts on one country should contribute once to a combined exposure view. Unknown coverage stays unknown. |
| 9 | `rule_fired` | Record matched countries, product evidence, measured share, threshold and rule version. Start with the country-share rule. Distinguish broad geographic overlap from confirmed product-specific restrictions. Leave the production-radius rule disabled until site evidence and hazard-specific distances exist. |
| 10 | `data_as_of` | Show the trade period, release and version receipt time alongside event occurrence, first seen, latest evidence and calculation cutoff. Retain each time internally. A recent event refresh cannot make a historical share current. |

**Example.** If two reports describe the same event affecting Indonesia and Malaysia, the unrounded sample 2023 palm shares for the two countries sum to **74.90%** after rounding. That is the share associated with the two countries under the country rule. It provides no evidence that 74.90% of imports stopped.

### Alternative sourcing · suggested definitions for Phase 6

Rank countries for a single HS6 and cutoff after excluding India and the disrupted origin. Show whether the candidate already supplies India. Keep the product's technical and regulatory constraints visible.

| # | Field in `gold_alternatives` | Suggested calculation and rationale |
|---|---|---|
| 11 | `world_export_volume` | For each exporter-year combine valid **annual BACI** India-bound and other-destination rows exactly once. Report tonnes for comparable products with adequate weight coverage. Otherwise use a separately labelled export value in USD. Consider the median of three complete annual totals to reduce one-year spikes. Show years and coverage. |
| 12 | `distance` | Great-circle kilometres between available country centroids, with the approximation shown. Use as a secondary comparison. Missing coordinates stay unknown. Actual transit time, freight cost and chokepoint exposure cannot be inferred. |
| 13 | `active_risk` | Use a dated status such as confirmed relevant restriction, other active local hazard, no matching event with healthy feeds, or unknown coverage. Resolve duplicate reports and expired events before scoring. A failed feed should never improve a rank. |
| 14 | `rank` | First set aside blocked or unevaluable candidates. For eligible candidates, show export scale, distance and event status separately. The architecture also mentions existing concentration. Test the change in HHI under a fixed reallocation before adding that factor. Publish weights and component contributions if a weighted score is adopted. |

For a transparent concentration check, move a fraction `δ` of total imports from affected source `a` to candidate `b`, holding the total fixed. The change in HHI is `2δ(s_b − s_a) + 2δ²`, for `0 ≤ δ ≤ s_a`. Moving 10 percentage points from a 50% supplier to a 20% supplier lowers HHI by 0.04. This is a hypothetical diversification comparison. It assumes that replacement is feasible.

The [ITC Export Potential Map methodology](https://umbraco.exportpotential.intracen.org/media/cklh2pi5/epa-methodology_230627.pdf) separates supply, demand and ease of trade. AXIS can approximate export history and proximity today. It lacks verified spare output, buyer qualification, contracts and lead times. Use the PRD's caveat **“Historical exports, not confirmed spare capacity.”** Compare ranks with an export-only baseline and report how often the top three change when each factor is omitted.

### Scenario simulator · suggested on-demand calculation

Define a cut `c` and replacement fraction `r` on 0–1, duration `m` in months, and affected share `s`. Under uniform monthly imports and unchanged prices, the gross annual value exposed to the cut is `T × s × c × m/12` USD. The remaining gap is `gross × (1 − r)`. The corresponding share of normal **during-window** imports is `s × c × (1 − r)`. Dividing by 12 is essential when converting months to a fraction of an annual baseline. If using monthly baselines, sum affected monthly flows directly instead.

For the **synthetic** 2023 Indonesian palm flow, a 50% cut for three months gives `$3,652,814,374 × 0.5 × 3/12 = $456.60 million` before replacement. That is 5.88% of annual baseline spending or 23.51% of normal spending in those three months. Illustrative replacement of 75%, 50% and 25% yields optimistic, central and pessimistic gaps of **$114.15m, $228.30m and $342.45m**. These are user assumptions, without probability weights. A physical shortfall requires a quantity baseline and quantity shares throughout. Inventory, substitution delays and price responses remain unobserved.

## 4. Reproducible checks and failure cases

**Scope.** The existing suite passed 47 tests with networking blocked. The single warning came from a deliberate socket attempt in the offline test. I ran a fresh sample build and a separate revision experiment in temporary directories. No live trade data, API keys, deployment or paid service was used. The following results test the proposed calculations independently of the unbuilt gold pipeline.

### Sample reconciliation

| Check | Result in one fresh sample build |
|---|---|
| BACI | 206 raw trade rows. Nine outside the watched list, two rejected, 180 accepted India imports and 15 accepted flows to other destinations. |
| Comtrade | 12 raw data rows across two months. Two World totals rejected, ten accepted imports. The two availability responses supply metadata. |
| Silver | 19 countries, 12 products, 190 India trade rows, 15 other-destination export rows, four rejects. Three accepted India rows lack weight. Afghanistan lacks centroid data. |
| Rejects | One negative BACI value, one unknown BACI exporter and the two Comtrade aggregates. Reprocessing a newly landed copy can add rejection records by run even when fact counts stay stable. |

**Synthetic 2023 BACI examples.** Recompute from each year's [raw fixture](../data/samples/baci/BACI_HS17_Y2023_V202601.csv) using only valid India-bound rows. Shares below are rounded for display. HHI uses unrounded fractions.

| HS6 | Accepted USD total | Supplier shares by value | HHI |
|---|---:|---|---:|
| 151110 | 7,769,724,166 | IDN 47.01%, MYS 27.89%, THA 25.10% | 0.361795 |
| 294110 | 413,713,606 | ITA 44.55%, DEU 37.97%, CHN 17.48% | 0.373197 |
| 854231 | 1,607,620,473 | KOR 58.32%, CHN 25.30%, TWN 16.37% | 0.431000 |

- **Value versus volume.** Indonesian palm oil accounts for 47.01% of value and 48.84% of tonnes. The choice changes the simulated physical gap. For Malaysia, the 2023 sample contains 2,495,457.146 tonnes to non-India destinations and 2,521,032.232 to India, giving 5,016,489.378 tonnes across recorded destinations.
- **Time window.** The 2023 fixture has only four observed years from 2020. Its five-year change and CAGR are null. In 2024 the Indonesian palm row has five years, +1.16 percentage points of share change and +15.57% annualised USD growth.
- **Test coverage.** All 60 synthetic product-years have three suppliers. HHI ranges from 0.333689 to 0.560401, so every band is high. Add equal shares across ten, five and four suppliers for 0.10, 0.20 and 0.25. Test exactly 0.15 separately. Test shares immediately below and at 5%, missing middle years, zero denominators, a missing start and a new supplier.
- **Incomplete denominator.** In [May 2023](../data/samples/comtrade/IND_M_202305.json), the two palm partners sum to $569,980,792.53 against a World row of $690,138,425.86. Coverage is 82.59%. Indonesia is 80.62% of named partners but 66.58% of the reported total. Retain this diagnostic outside the country facts. Investigate missing or residual partners before publishing provisional shares.

### A replay failure that the existing tests miss

The [as-of test](../pipeline/tests/test_silver.py) checks whether a key was ingested by a cutoff. It does not test whether the **value shown** was then available. I used the sample Indonesia → India, May 2023, HS 151110 row to test that distinction.

| Simulated step | Observation |
|---|---|
| 1 February 2025 | Load the initial value of $459,524,577.59. |
| 1 March publication, 1 April ingestion | Add a second bronze payload for the same key with a deliberately changed value of $12,345 and rebuild silver. |
| Ask for 15 February after rebuilding | `fact_trade_as_of` returns **$12,345**, carrying the March publication and the original February ingestion date. The earlier answer should be **$459,524,577.59**. |

**Suggested repair.** Retain release-level rows with each version's own receipt time and a separate first-seen time for the key. Filter eligible versions by publication and actual receipt before ranking versions and recomputing denominators, HHI, trends and matches. Filtering the overwritten row on publication alone would lose the original answer. Apply the same rule to corrections, withdrawn events and historical reference mappings. For gold trend provenance, include the years used in the trend as well as the current denominator.

For events predating AXIS, distinguish two questions. “What did AXIS see?” requires contemporaneous ingestion records. “What was publicly available?” requires archived releases and contemporaneous event reports. Call the latter a reconstruction. When only revised data are available, label the exercise retrospective and avoid claiming warning lead time.

## 5. What prior work supports

| Evidence | Finding that matters for AXIS | Practical consequence |
|---|---|---|
| [Arvis et al. (2025), World Bank working paper 11243](https://documents.worldbank.org/en/publication/documents-reports/documentdetail/099341110292590566) and [replication project](https://reproducibility.worldbank.org/catalog/363) | Exposure and vulnerability answer different questions. Concentration, volatility and logistics complexity contribute different information. | Use shares and HHI to describe direct sourcing. Report indirect dependencies and logistics coverage as unknown. Consider volatility as a separate diagnostic after monthly coverage improves. |
| [Bonnet & Ciani (2023), European Commission JRC semiconductor SCAN application](https://publications.jrc.ec.europa.eu/repository/handle/JRC133736) | SCAN assesses structural concentration and substitutability separately from changes in trade quantities and prices across 74 semiconductor-chain products. | Keep the annual baseline and a monthly distress view separate. Four AXIS chip codes cover selected products. Compare same-month quantities year over year and unit values only with consistent units and adequate coverage. |
| [Khanna, Morales & Pandalai-Nayar, NBER 30689](https://doi.org/10.3386/w30689), Indian firm transactions | Lockdown exposure affected buyer links, inputs and sales. Complex products with fewer suppliers also had more persistent relationships in this setting. | A high HHI alone cannot predict realised disruption. Test whether the flag adds information beyond the largest supplier's share. |
| [Barrot & Sauvagnat (2016), QJE](https://doi.org/10.1093/qje/qjw018) | Losses transmitted by disaster-affected suppliers were larger for specific inputs. | Treat matching a common HS6 as a first screen. Pharma qualification and chip compatibility require additional evidence before recommending substitution. |
| [Carvalho et al. (2021), QJE](https://doi.org/10.1093/qje/qjaa044) | Firm-level evidence after the Japanese earthquake identifies upstream and downstream effects through direct and indirect links. | Country overlap is a transparent first screen. It cannot identify impacted facilities or compute indirect propagation without network data. |
| [Vishnuthilak et al. (2024), IFAC-PapersOnLine](https://doi.org/10.1016/j.ifacol.2024.09.178) | Studies headline relevance for sourcing using risk type and geography, among other attributes. | Evaluate article relevance, event location and exposure matching separately. A correctly extracted headline can still trigger a wrong alert. |
| [IMF and Oxford PortWatch](https://www.imf.org/en/news/articles/2023/11/13/pr23390-imf-university-oxford-launch-portwatch-platform-monitor-simulate-trade-disruptions) | Vessel observations support maritime monitoring and simulations of disruption spillovers. | A Red Sea route interruption can affect trade between two countries outside the event area. A centroid distance cannot establish route usage. Use the case to expose the v1 coverage boundary. |

These sources support the mechanisms and comparisons. None establishes a calibrated loss probability, replacement rate, universal event radius, optimal 5% cutoff or ranking weight for AXIS's twelve products.

## 6. Suggested priorities and acceptance checks

| Priority | Decision or experiment | Evidence of success |
|---|---|---|
| Before publishing exposure | Confirm the live archive, product and country headers, HS edition, reporter, partner detail, API errors, units and coverage. Preserve `classificationCode`, reported/estimated flags and aggregate indicators when available. Check rejects by value as well as count. | A documented release, last complete year and reconcilable denominators for one product per group. Unexplained gaps are visible. No trade claim uses synthetic numbers. |
| Before scheduling | [Comtrade skipping](../pipeline/ingest/comtrade.py) currently keys on month alone. Include query scope and recheck availability for revised releases. Validate empty or truncated bodies before marking complete. The BACI fetcher currently re-downloads on each ingestion. | Adding a watched code backfills older months. A revised month gets a new version. Repeating the same valid pull leaves facts unchanged. A fresh rebuild and incremental build agree after a code removal or source correction. |
| Phase 2 | Reproduce the three benchmarks and edge cases with independent Python and SQL calculations. Compare DuckDB and Spark when the second runner exists. | Shares sum to one within `1e-9` for positive totals. One row per product, exporter and year. HHI stays in `[1/n, 1]`. Tests cover changes to thresholds and gaps in calendar years. |
| Before F4–F5 alerts | On the planned labelled set, include irrelevant and filtered-out articles. Split by underlying event and time so syndicated copies cannot appear on both sides. Compare keyword, local and hosted extraction on identical cases. | Report precision, recall, F1 and counts for relevance and correct country/product. Separately count duplicate alerts, incorrect merges and missed events. A broken feed displays stale or unknown status. |
| Before F6–F7 | Vary cut, duration, replacement and alternative weights. Compare ranks with and without existing concentration. | Zero cut or full replacement yields zero gap. Gaps increase weakly with cuts and duration under a fixed baseline. Optimistic ≤ central ≤ pessimistic. Missing distances or weights never become zeros by default. |
| Before F10 replay | Re-run the revision experiment, freeze input versions and define the observation window before examining outcomes. | February recovers the old value, March still uses it for an AXIS-observed replay, and April uses the revision. Each case identifies information unavailable at the cutoff. |

**Three case checks for the PRD.** For the [2022 Indonesia palm restrictions](https://www.ifpri.org/blog/food-export-restrictions-have-eased-russia-ukraine-war-continues-concerns-remain-key/), separate announcement, effective and lift dates, check the products covered and compare India's Indonesia-origin tonnes with total tonnes and other origins. For the [2023–24 Red Sea disruption](https://www.imf.org/-/media/files/publications/reo/mcd-cca/2024/update/january/english/text.pdf#page=3), record route exposure as unknown when route evidence is absent. For the [April 2024 Taiwan earthquake](https://www.usgs.gov/news/featured-story/strong-quake-and-aftershocks-rattle-eastern-taiwan), check that repeated reports produce one event and aftershocks remain distinguishable. Compare the first one and three complete months after each event with the same months a year earlier, using available monthly vintages. Report confounders and missing coverage. Three retrospective examples can demonstrate behaviour, but cannot establish predictive accuracy or causal impact.
