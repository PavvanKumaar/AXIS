# Sample fixtures

Small offline fixtures for tests, CI and `axis-pipeline build --sample`. **The numbers are
synthetic.** They are not real trade figures, and nothing in the product may quote them. The
file names, column headers, units and code schemes follow the real sources, so the code paths
are the same ones a live run uses. Task 5.3 checks them against a real download.

## `baci/`: a CEPII BACI HS17 release cut down to a few rows

| File | Real counterpart | Columns |
| --- | --- | --- |
| `BACI_HS17_Y{2020..2024}_V202601.csv` | one file per year inside `BACI_HS17_V202601.zip` | `t` year, `i` exporter, `j` importer, `k` HS6, `v` value in **thousand USD**, `q` quantity in **tonnes** (`NA` when missing) |
| `country_codes_V202601.csv` | the release's country file | `country_code, country_name, country_iso2, country_iso3` |
| `product_codes_HS17_V202601.csv` | the release's product file | `code, description` |

In sample mode the pipeline zips these files the way the release does (with fixed timestamps,
so the checksum is stable) and lands the zip in bronze.

What the rows cover:
- India (699) imports of the 12 watched codes from 3 exporters each, 2020–2024 (180 rows).
- World exports of HS 151110 that don't go to India (for example Malaysia → Pakistan), 2022–2024. These are kept for fallback ranking.
- Flows that must be filtered out: Brazil → China soya beans (120190), USA → China maize (100590), Indonesia → India coal (270112).
- Rows meant to be rejected: Colombia → India 151110 2023 with value `-10.000` (`negative_value`), and exporter `999`, which is not in the country file (`unknown_country_code`).
- One missing quantity: 854231 from 490 (Taiwan) in 2021 has `q = NA`.

## `comtrade/`: two recorded UN Comtrade responses

- `IND_M_202305.json` and `IND_M_202306.json`: `GET /data/v1/get/C/M/HS` for reporter 699, flow M, the watched codes. Each holds `primaryValue` in USD, `netWgt` in kg and HS2022 (`H6`) codes. Each includes one `World` (partner 0) row, which goes to `fact_trade_reported_total` (India's reported total, not a source country), and one row with a null `netWgt`.
- `availability_IND_M_{period}.json`: `GET /data/v1/getDa/C/M/HS`. Its `lastReleased` becomes `published_at`.

## Hand check: HS 151110, importer IND, source `baci`, year 2023

From `baci/BACI_HS17_Y2023_V202601.csv`, rows with `j = 699` and `k = 151110`:

| Exporter | `v` (thousand USD) | Kept? |
| --- | ---: | --- |
| 360 Indonesia | 3,652,814.374 | yes |
| 458 Malaysia | 2,166,962.971 | yes |
| 764 Thailand | 1,949,946.821 | yes |
| 170 Colombia | -10.000 | no: `negative_value` |
| 999 (unknown) | 1,500.000 | no: `unknown_country_code` |

Sum of kept rows: 3,652,814.374 + 2,166,962.971 + 1,949,946.821 = 7,769,724.166 thousand USD.

Hand-check total (value_usd): 7769724166
