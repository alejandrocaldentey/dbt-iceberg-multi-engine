# ADR 0001 — One dbt project, two engines, the same Iceberg tables

- **Status:** Accepted — signed by Alejandro Caldentey on 2026-12-09. Results in the README (7 and 9 Dec 2026).
- **Date:** 2026-12-06
- **Deciders:** Alejandro Caldentey

## Thesis (case 2 of the innovation series)

> With an open table format, the query engine becomes a commodity: the same dbt project can run on
> a free embedded engine or on a serverless cloud engine, write to the same Iceberg catalog, and give
> identical results. What is left to choose on is cost, speed and the small things that break.

**Signal.** Open table formats moved from "lakehouse vendors" to every cloud: AWS ships S3 Tables
(managed Iceberg), dbt-athena writes to it since 1.11.1 and DuckDB reads and writes Iceberg REST
catalogs. In our job-market radar (483 offers, last 30 days, 6 Dec 2026) AWS appears in 30%,
dbt in 20% and Iceberg in only 2.5%: dbt and AWS are today's demand, Iceberg is the 2027/2028 bet.

**Hypotheses we can falsify.**

1. Parity: both engines produce row-identical marts from the same raw data.
2. Cost: at small volumes Athena's bill is driven by the **number of queries** (10 MB minimum per
   query), not by data volume; DuckDB on a CI runner costs nothing extra.
3. Friction: the engine-specific code fits in one macro file (`transform/macros/engine.sql`).
4. Governance travels with the project: the same dbt model contract (column names and types) and
   the same tests pass on both engines.

## Options considered

| Option | Engine(s) | Catalog / storage | Why not (or why) |
|---|---|---|---|
| **A. dbt + Athena + DuckDB on S3 Tables** | Athena (prod), DuckDB (CI and parity) | S3 Tables, Glue federated catalog | **Chosen**: both engines serverless or free, AWS-native governance |
| B. dbt-glue (Spark) on S3 Tables | Glue interactive sessions | S3 Tables | Spark start-up and per-DPU minimums are heavy for a small daily load |
| C. Snowflake or Databricks with Iceberg | Warehouse / SQL warehouse | Polaris / Unity Catalog | Already covered by the clinical cases; a paid warehouse hides the engine question |
| D. Self-hosted catalog (Lakekeeper, Nessie) | Any | Own REST catalog on S3 | More moving parts to run; the point is the engine, not the catalog |

## Decision

Option A. Pull requests build everything on DuckDB with fixture data and never touch AWS. The main
branch loads live data to S3, builds the marts with Athena into S3 Tables (`athena_*` namespaces),
rebuilds them with DuckDB from the same raw files, and `compare/engines.py` diffs the two, row by row,
by reading Athena's Iceberg tables from DuckDB. Every run reports parity, speed and Athena's bill.

## Consequences

- ✅ The comparison runs on every main build, not once in a notebook: drift is caught.
- ✅ No AWS keys anywhere: GitHub OIDC, main branch only ([ADR 0002](0002-aws-bootstrap.md)).
- ⚠️ DuckDB reads S3 Tables through an experimental extension; we pin versions and log what breaks in
  [engine-differences.md](../engine-differences.md).
- ✅ Two writers since 9 Dec 2026: DuckDB writes its own marts into S3 Tables and Athena reads them back, with
  matching row counts and sums on 4 of 4 marts. Schema can still drift between writers (finding #10 in
  [engine-differences.md](../engine-differences.md)), so the model contract pins every type.

## When we would revisit

- DuckDB's Iceberg extension leaves experimental status → drop the version pins and re-run the parity check.
- Data grows past what a CI runner holds in memory → DuckDB moves to a scheduled container or MotherDuck.
