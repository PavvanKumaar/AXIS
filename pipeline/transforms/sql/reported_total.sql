-- fact_trade_reported_total: Comtrade rows whose partner is World (code 0), India's reported
-- total imports per HS6 and month. Kept apart from fact_trade (they are not a source country)
-- and not counted as rejects. The "Recent months" view uses them for coverage.
-- Per flow, the latest by published_at, then run; ingested_at is the first receipt of that
-- release and value.
WITH totals AS (
    SELECT source, importer_iso3, hs6, period,
           SUM(value_usd) AS value_usd, SUM(quantity_t) AS quantity_t,
           release, published_at, run_id, fetched_at
    FROM trade_typed
    WHERE is_reported_total AND reject_reason IS NULL
    GROUP BY source, importer_iso3, hs6, period, release, published_at, run_id, fetched_at
),
ranked AS (
    SELECT
        t.*,
        ROW_NUMBER() OVER (
            PARTITION BY source, importer_iso3, hs6, period
            ORDER BY published_at DESC, run_id DESC) AS rn,
        MIN(fetched_at) OVER (
            PARTITION BY source, importer_iso3, hs6, period, release, value_usd, quantity_t)
            AS first_fetched_at
    FROM totals t
)
SELECT source, importer_iso3, hs6, period, value_usd, quantity_t, release, published_at,
       first_fetched_at AS ingested_at, run_id
FROM ranked
WHERE rn = 1
