-- Valid rows from the landed files, one per natural key per run.
-- Several HS2022 codes may map to one HS2017 code, so values are summed within a run.
-- target: fact_trade holds India's imports; fact_export_supply holds other BACI flows of watched codes.
SELECT
    CASE WHEN importer_iso3 = 'IND' THEN 'fact_trade' ELSE 'fact_export_supply' END AS target,
    source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
    SUM(value_usd)  AS value_usd,
    SUM(quantity_t) AS quantity_t,
    release, published_at, run_id, fetched_at
FROM trade_typed
WHERE reject_reason IS NULL
  AND NOT is_reported_total
  AND (importer_iso3 = 'IND' OR source = 'baci')
GROUP BY source, exporter_iso3, importer_iso3, hs6, period, granularity, period_start,
         release, published_at, run_id, fetched_at
