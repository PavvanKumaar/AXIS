-- Code-years whose India BACI rows all have value 0: no shares are published for them, and
-- the build report lists them. Same inputs and release choice as gold_exposure.sql.
WITH baci_release AS (
    SELECT release
    FROM gold_input
    WHERE source = 'baci'
    GROUP BY release
    ORDER BY MAX(published_at) DESC, release DESC
    LIMIT 1
)
SELECT f.hs6, CAST(f.period AS INT) AS year
FROM gold_input f
JOIN baci_release r ON r.release = f.release
WHERE f.source = 'baci' AND f.importer_iso3 = 'IND'
GROUP BY f.hs6, CAST(f.period AS INT)
HAVING SUM(f.value_usd) <= 0
