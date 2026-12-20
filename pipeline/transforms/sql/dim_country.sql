-- dim_country: one row per country from the BACI release's country file, keyed by ISO3.
-- Region and centroid come from config/countries.csv (nullable until a country is added there).
-- Aggregates (World, "Areas, nes", ...) are excluded here and reported in dim_country_rejects.
SELECT
    trim(c.country_iso3)            AS iso3,
    trim(c.country_name)            AS name,
    r.region                        AS region,
    r.lat                           AS lat,
    r.lon                           AS lon,
    trim(c.country_code)            AS source_code,
    'baci'                          AS source,
    c.release                       AS release,
    CAST(c.fetched_at AS TIMESTAMP) AS ingested_at
FROM stg_country_codes c
LEFT JOIN ref_countries r ON r.iso3 = trim(c.country_iso3)
LEFT JOIN ref_aggregates a ON a.code = trim(c.country_code)
WHERE a.code IS NULL
