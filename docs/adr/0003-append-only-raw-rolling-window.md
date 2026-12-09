# ADR 0003 — Append-only raw files, rolling window, latest value wins in staging

- **Status:** Accepted — signed by Alejandro Caldentey on 2026-12-09.
- **Deciders:** Alejandro Caldentey
- **Date:** 2026-12-06

## Decision

Ingestion writes new Parquet files on every run (backfill since 2024-01-01 once, then the last 7 days
daily) and never updates raw. Staging keeps the most recent `ingested_at` per key with a window
function. Marts are rebuilt as tables. Same pattern as case 1 (rolling window + idempotent merge),
expressed in SQL so that both engines run it unchanged.

## Why not incremental Iceberg MERGE in the marts (yet)

Athena supports MERGE on Iceberg, but on S3 Tables dbt cannot `--full-refresh` an incremental model
(S3 Tables has no `ALTER TABLE ... RENAME`). At ~100k hourly rows a full rebuild is cheaper to reason
about. We revisit when a rebuild scans more than the 1 GB per-query limit.

## Simplifications we accept

- One weather point per country (its rough centroid). Wind and sun vary inside a country; the
  weather columns are explanatory context, not a forecast input.
- Hours with fewer than 3 of 4 quarter-hours are dropped rather than averaged.
