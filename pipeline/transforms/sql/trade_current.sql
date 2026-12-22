-- The current trade facts (fact_trade, fact_export_supply) from the version history.
-- Per flow, the latest version by published_at, then run. Within one source release the
-- newest landed copy is authoritative: a flow that copy no longer contains is left out (its
-- versions stay in the history). A BACI copy covers the whole release; a Comtrade data file
-- covers one period.
-- Inputs: trade_versions (all versions), trade_new (valid landed rows per run), stg_copies.
WITH latest AS (
    SELECT
        v.*,
        ROW_NUMBER() OVER (
            PARTITION BY source, exporter_iso3, importer_iso3, hs6, period
            ORDER BY published_at DESC, run_id DESC) AS rn
    FROM trade_versions v
),
ranked_copies AS (
    SELECT
        c.source, c.release, c.scope, c.run_id,
        ROW_NUMBER() OVER (
            PARTITION BY c.source, c.release, c.scope
            ORDER BY CAST(c.fetched_at AS TIMESTAMP) DESC, c.run_id DESC) AS rn
    FROM stg_copies c
),
present AS (
    SELECT DISTINCT source, exporter_iso3, importer_iso3, hs6, period, run_id
    FROM trade_new
)
SELECT l.source, l.exporter_iso3, l.importer_iso3, l.hs6, l.period, l.granularity, l.period_start,
       l.value_usd, l.quantity_t, l.release, l.published_at, l.ingested_at, l.run_id
FROM latest l
JOIN ranked_copies c
  ON c.rn = 1 AND c.source = l.source AND c.release = l.release
 AND c.scope = CASE WHEN l.source = 'comtrade' THEN l.period ELSE '' END
JOIN present p
  ON p.source = l.source AND p.exporter_iso3 = l.exporter_iso3
 AND p.importer_iso3 = l.importer_iso3 AND p.hs6 = l.hs6 AND p.period = l.period
 AND p.run_id = c.run_id
WHERE l.rn = 1
