-- Every rejected row with its reason, for the reject report.
SELECT source, run_id, target, reason, record FROM dim_country_rejects
UNION ALL
SELECT source, run_id,
       CASE WHEN importer_iso3 = 'IND' OR source = 'comtrade' THEN 'fact_trade' ELSE 'fact_export_supply' END
           AS target,
       reject_reason AS reason, record
FROM trade_typed
WHERE reject_reason IS NOT NULL
