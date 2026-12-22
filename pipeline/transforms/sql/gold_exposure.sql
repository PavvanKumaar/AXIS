-- gold_exposure: import share, HHI and band, major-source flag, five-year trend and weight
-- coverage per HS6, source country and year. Mirrors axis_pipeline.metrics.exposure.
-- Inputs: gold_input (trade facts: fact_trade, or the as-of versions for a replay),
-- ref_metrics (thresholds from config/metrics.yaml), ref_watched.
-- Only India's BACI annual rows of one release are used (the release published last), and
-- shares are over every valid exporter before any watchlist filter, rounding or grouping.
-- Band and flag comparisons round to 12 decimals so float noise cannot cross a threshold.
WITH params AS (
    SELECT hhi_moderate, hhi_high, major_source_share, min_quantity_coverage,
           trend_window_years - 1 AS span
    FROM ref_metrics
),
baci_release AS (
    SELECT release
    FROM gold_input
    WHERE source = 'baci'
    GROUP BY release
    ORDER BY MAX(published_at) DESC, release DESC
    LIMIT 1
),
facts AS (
    SELECT f.hs6, f.exporter_iso3, CAST(f.period AS INT) AS year, f.value_usd, f.quantity_t,
           f.release, f.published_at, f.ingested_at
    FROM gold_input f
    JOIN baci_release r ON r.release = f.release
    WHERE f.source = 'baci' AND f.importer_iso3 = 'IND'
),
code_year AS (
    SELECT hs6, year,
           SUM(value_usd) AS total,
           SUM(CASE WHEN quantity_t IS NOT NULL THEN value_usd ELSE CAST(0 AS DOUBLE) END) AS weighed
    FROM facts
    GROUP BY hs6, year
),
shares AS (
    SELECT f.hs6, f.exporter_iso3, f.year, f.value_usd, f.quantity_t, f.release,
           f.value_usd / c.total AS share,
           c.weighed / c.total   AS quantity_coverage
    FROM facts f
    JOIN code_year c ON c.hs6 = f.hs6 AND c.year = f.year
    WHERE c.total > 0
),
concentration AS (
    SELECT hs6, year, SUM(share * share) AS hhi
    FROM shares
    GROUP BY hs6, year
),
history AS (
    SELECT s.hs6, s.exporter_iso3, s.year, COUNT(*) AS years_available
    FROM shares s
    CROSS JOIN params p
    JOIN shares w
      ON w.hs6 = s.hs6 AND w.exporter_iso3 = s.exporter_iso3
     AND w.year BETWEEN s.year - p.span AND s.year
    GROUP BY s.hs6, s.exporter_iso3, s.year
),
point_in_time AS (
    -- The latest publication and receipt among the facts used: the code-year (its total) and
    -- every year of the trend window.
    SELECT c.hs6, c.year, MAX(f.published_at) AS published_at, MAX(f.ingested_at) AS ingested_at
    FROM code_year c
    CROSS JOIN params p
    JOIN facts f ON f.hs6 = c.hs6 AND f.year BETWEEN c.year - p.span AND c.year
    GROUP BY c.hs6, c.year
)
SELECT
    s.hs6,
    w.commodity_group,
    s.exporter_iso3,
    s.year,
    s.value_usd,
    s.quantity_t,
    s.quantity_coverage,
    s.share,
    st.share AS share_start,
    h.hhi,
    CASE WHEN ROUND(h.hhi, 12) >= p.hhi_high THEN 'high'
         WHEN ROUND(h.hhi, 12) >= p.hhi_moderate THEN 'moderate'
         ELSE 'low' END AS hhi_band,
    ROUND(s.share, 12) >= p.major_source_share AS is_major_source,
    CASE WHEN st.share IS NOT NULL THEN (s.share - st.share) * 100 END AS share_change_pp,
    CASE WHEN st.value_usd > 0
         THEN POWER(s.value_usd / st.value_usd, CAST(1 AS DOUBLE) / CAST(p.span AS DOUBLE)) - 1
    END AS value_cagr,
    y.years_available,
    s.quantity_coverage < p.min_quantity_coverage AS tonnage_incomplete,
    s.release,
    t.published_at,
    t.ingested_at
FROM shares s
CROSS JOIN params p
JOIN concentration h ON h.hs6 = s.hs6 AND h.year = s.year
JOIN history y ON y.hs6 = s.hs6 AND y.exporter_iso3 = s.exporter_iso3 AND y.year = s.year
JOIN point_in_time t ON t.hs6 = s.hs6 AND t.year = s.year
LEFT JOIN shares st
  ON st.hs6 = s.hs6 AND st.exporter_iso3 = s.exporter_iso3 AND st.year = s.year - p.span
LEFT JOIN ref_watched w ON w.hs6 = s.hs6
