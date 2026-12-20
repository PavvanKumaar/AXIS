-- Upsert on the natural key (source, exporter, importer, hs6, period).
-- The newest release wins (then the newest run); ingested_at stays the earliest time AXIS saw the row.
-- Phase 2 runs the same rule as a Delta MERGE.
WITH candidates AS (
    SELECT source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
           value_usd, quantity_t, release, published_at, run_id, ingested_at
    FROM trade_existing
    UNION ALL
    SELECT source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
           value_usd, quantity_t, release, published_at, run_id, fetched_at AS ingested_at
    FROM trade_new
),
ranked AS (
    SELECT
        c.*,
        ROW_NUMBER() OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
            ORDER BY published_at DESC, run_id DESC
        ) AS rn,
        MIN(ingested_at) OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
        ) AS first_ingested_at
    FROM candidates c
)
SELECT source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
       value_usd, quantity_t, release, published_at, first_ingested_at AS ingested_at, run_id
FROM ranked
WHERE rn = 1
