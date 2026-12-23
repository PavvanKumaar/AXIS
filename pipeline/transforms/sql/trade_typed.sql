-- Every BACI and Comtrade row, typed and converted, with the reason it is rejected (if any)
-- and whether it is a Comtrade reported total (partner World).
-- BACI: value in thousand USD -> USD; quantity already in tonnes; period is a year.
-- Comtrade: value in USD; net weight in kg -> tonnes; period YYYYMM; HS2022 mapped to HS2017.
WITH baci AS (
    SELECT
        'baci' AS source, b.run_id, b.release,
        CAST(b.published_at AS TIMESTAMP) AS published_at,
        CAST(b.fetched_at AS TIMESTAMP)   AS fetched_at,
        trim(b.i) AS exporter_code,
        trim(b.j) AS importer_code,
        lpad(trim(b.k), 6, '0') AS hs6,
        'year' AS granularity,
        CASE WHEN length(trim(b.t)) = 4 THEN trim(b.t) END AS period,
        TRY_CAST(CASE WHEN length(trim(b.t)) = 4 THEN concat(trim(b.t), '-01-01') END AS DATE)
            AS period_start,
        TRY_CAST(trim(b.v) AS DOUBLE) * 1000 AS value_usd,
        TRY_CAST(trim(b.q) AS DOUBLE)        AS quantity_t,
        concat_ws('|', b.t, b.i, b.j, b.k, b.v, b.q) AS record
    FROM stg_baci b
),
comtrade AS (
    SELECT
        'comtrade' AS source, c.run_id, c.release,
        CAST(c.published_at AS TIMESTAMP) AS published_at,
        CAST(c.fetched_at AS TIMESTAMP)   AS fetched_at,
        trim(c.partner_code)  AS exporter_code,
        trim(c.reporter_code) AS importer_code,
        m.hs17 AS hs6,
        'month' AS granularity,
        CASE WHEN length(trim(c.period)) = 6
             THEN concat(substr(trim(c.period), 1, 4), '-', substr(trim(c.period), 5, 2)) END
            AS period,
        TRY_CAST(CASE WHEN length(trim(c.period)) = 6
             THEN concat(substr(trim(c.period), 1, 4), '-', substr(trim(c.period), 5, 2), '-01') END
            AS DATE) AS period_start,
        TRY_CAST(c.primary_value AS DOUBLE)     AS value_usd,
        TRY_CAST(c.net_wgt AS DOUBLE) / 1000    AS quantity_t,
        concat_ws('|', c.period, c.reporter_code, c.partner_code, c.cmd_code, c.primary_value, c.net_wgt)
            AS record
    FROM stg_comtrade c
    LEFT JOIN ref_hs_map m ON m.hs22 = trim(c.cmd_code)
    WHERE c.flow_code = 'M'
),
unioned AS (
    -- Comtrade partner 0 (World) is India's reported total, not a source country: it goes to
    -- fact_trade_reported_total instead of being rejected.
    SELECT b.*, FALSE AS is_reported_total FROM baci b
    UNION ALL
    SELECT c.*, c.exporter_code = '0' AS is_reported_total FROM comtrade c
)
SELECT
    u.source, u.run_id, u.release, u.published_at, u.fetched_at,
    ex.iso3 AS exporter_iso3,
    im.iso3 AS importer_iso3,
    u.hs6, u.granularity, u.period, u.period_start, u.value_usd, u.quantity_t, u.record,
    u.is_reported_total,
    CASE
        WHEN u.period_start IS NULL THEN 'bad_period'
        WHEN ai.code IS NOT NULL OR (ae.code IS NOT NULL AND NOT u.is_reported_total)
            THEN 'aggregate_partner'
        WHEN im.iso3 IS NULL OR (ex.iso3 IS NULL AND NOT u.is_reported_total)
            THEN 'unknown_country_code'
        WHEN w.hs6 IS NULL THEN 'unknown_commodity_code'
        WHEN u.value_usd IS NULL THEN 'missing_value'
        WHEN u.value_usd < 0 THEN 'negative_value'
        WHEN u.quantity_t < 0 THEN 'negative_quantity'
    END AS reject_reason
FROM unioned u
LEFT JOIN ref_aggregates ae ON ae.code = u.exporter_code
LEFT JOIN ref_aggregates ai ON ai.code = u.importer_code
LEFT JOIN dim_country ex ON ex.source_code = u.exporter_code
LEFT JOIN dim_country im ON im.source_code = u.importer_code
LEFT JOIN ref_watched w ON w.hs6 = u.hs6
