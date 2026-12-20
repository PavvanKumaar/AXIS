-- Country-file rows that are regions or totals, not countries.
SELECT
    'baci'                 AS source,
    c.run_id               AS run_id,
    'dim_country'          AS target,
    'aggregate_partner'    AS reason,
    concat_ws('|', trim(c.country_code), trim(c.country_name)) AS record
FROM stg_country_codes c
JOIN ref_aggregates a ON a.code = trim(c.country_code)
