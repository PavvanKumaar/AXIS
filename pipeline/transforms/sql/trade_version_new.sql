-- New versions of trade flows, to append to the version history (fact_trade_version,
-- fact_export_supply_version). Inputs: trade_existing (the stored versions) and trade_new
-- (every valid landed row for the table, one per flow per run).
-- A landed row is a new version when its release, published_at, value or quantity differs
-- from the previous version of its flow, in the order AXIS received them. Re-landing
-- identical data adds nothing. A version keeps the receive time (manifest fetched_at) of the
-- run that landed it, so as-of queries return what AXIS knew at the time.
WITH stored_runs AS (
    SELECT DISTINCT source, exporter_iso3, importer_iso3, hs6, period, run_id
    FROM trade_existing
),
incoming AS (
    SELECT n.source, n.exporter_iso3, n.importer_iso3, n.hs6, n.period, n.granularity,
           n.period_start, n.value_usd, n.quantity_t, n.release, n.published_at,
           n.fetched_at AS ingested_at, n.run_id
    FROM trade_new n
    LEFT JOIN stored_runs s
      ON s.source = n.source AND s.exporter_iso3 = n.exporter_iso3
     AND s.importer_iso3 = n.importer_iso3 AND s.hs6 = n.hs6 AND s.period = n.period
     AND s.run_id = n.run_id
    WHERE s.run_id IS NULL
),
candidates AS (
    SELECT source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
           value_usd, quantity_t, release, published_at, ingested_at, run_id, 0 AS is_new
    FROM trade_existing
    UNION ALL
    SELECT source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
           value_usd, quantity_t, release, published_at, ingested_at, run_id, 1 AS is_new
    FROM incoming
),
sequenced AS (
    SELECT
        c.*,
        ROW_NUMBER() OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
            ORDER BY ingested_at, run_id) AS seq,
        LAG(value_usd) OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
            ORDER BY ingested_at, run_id) AS prev_value_usd,
        LAG(quantity_t) OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
            ORDER BY ingested_at, run_id) AS prev_quantity_t,
        LAG(release) OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
            ORDER BY ingested_at, run_id) AS prev_release,
        LAG(published_at) OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
            ORDER BY ingested_at, run_id) AS prev_published_at
    FROM candidates c
)
SELECT source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
       value_usd, quantity_t, release, published_at, ingested_at, run_id
FROM sequenced
WHERE is_new = 1
  AND (seq = 1
       OR value_usd IS DISTINCT FROM prev_value_usd
       OR quantity_t IS DISTINCT FROM prev_quantity_t
       OR release IS DISTINCT FROM prev_release
       OR published_at IS DISTINCT FROM prev_published_at)
