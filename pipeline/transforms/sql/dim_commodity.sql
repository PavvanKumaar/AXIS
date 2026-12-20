-- dim_commodity: the watched HS6 codes with the official description from the BACI product file.
SELECT
    w.hs6                           AS hs6,
    trim(p.description)             AS description,
    'HS17'                          AS hs_revision,
    w.commodity_group               AS commodity_group,
    'baci'                          AS source,
    p.release                       AS release,
    CAST(p.fetched_at AS TIMESTAMP) AS ingested_at
FROM ref_watched w
LEFT JOIN stg_product_codes p ON lpad(trim(p.code), 6, '0') = w.hs6
