-- One-time setup for AXIS in a Databricks workspace (Phase 2, design §9).
-- Run it once in the workspace SQL editor (a serverless SQL warehouse)
-- before the first `databricks bundle deploy`. The job never creates these
-- itself, because Free Edition permissions vary. Safe to run again.

CREATE CATALOG IF NOT EXISTS axis
  COMMENT 'AXIS: India import exposure for watched commodities';

CREATE SCHEMA IF NOT EXISTS axis.bronze
  COMMENT 'Raw source files as landed by the ingest (volume raw)';
CREATE SCHEMA IF NOT EXISTS axis.silver
  COMMENT 'Cleaned trade facts and reference data built by axis-trade-build';
CREATE SCHEMA IF NOT EXISTS axis.gold
  COMMENT 'Exposure metrics built by axis-trade-build';

-- Same source=/date=/run_id= tree and _manifest.jsonl as the local lake.
CREATE VOLUME IF NOT EXISTS axis.bronze.raw
  COMMENT 'Bronze files uploaded by the trade-ingest workflow';
