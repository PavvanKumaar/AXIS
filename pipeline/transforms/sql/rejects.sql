-- Every rejected record with its reason, for the reject report. A record is held once per
-- source, target and reason however many times its file is landed (run_id is the first run
-- that rejected it). value_usd is the rejected value where the row has one.
WITH all_rejects AS (
    SELECT source, run_id, target, reason, record, CAST(NULL AS DOUBLE) AS value_usd
    FROM dim_country_rejects
    UNION ALL
    SELECT source, run_id,
           CASE WHEN importer_iso3 = 'IND' OR source = 'comtrade' THEN 'fact_trade'
                ELSE 'fact_export_supply' END AS target,
           reject_reason AS reason, record, value_usd
    FROM trade_typed
    WHERE reject_reason IS NOT NULL
)
SELECT source, MIN(run_id) AS run_id, target, reason, record, MIN(value_usd) AS value_usd
FROM all_rejects
GROUP BY source, target, reason, record
