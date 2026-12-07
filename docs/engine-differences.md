# What breaks when you swap the engine

A running log. Each entry: what happened, where the fix lives, and whether it is a real engine
difference or a tooling gap.

| # | Where | What broke | Fix | Kind |
|---|---|---|---|---|
| 1 | dbt config | `catalogs.yml` v2 is read by every adapter in the project. dbt-duckdb 1.11 rejects it, so a project that targets both engines cannot use it. | Route Athena to S3 Tables through the model `database` (`s3tablescatalog/<bucket>`), which dbt-athena recognises, in `dbt_project.yml`. No catalogs.yml. | Tooling gap |
| 2 | Timestamps | Athena's `from_unixtime` returns a zoned timestamp; Iceberg on Athena wants `timestamp(6)` without zone. DuckDB's `to_timestamp` returns `TIMESTAMPTZ`. | `epoch_to_ts` macro, one line per engine. Keys use epoch integers so they match byte for byte. | Engine difference |
| 3 | S3 Tables DDL | No `ALTER TABLE ... RENAME`: dbt drops and recreates tables (no atomic swap) and cannot `--full-refresh` incremental models. | Tables, not incremental, for now ([ADR 0003](adr/0003-append-only-raw-rolling-window.md)). | Storage limitation |
| 4 | dbt config | `config(**macro())` is rejected: dbt parses inline config statically. | Engine routing moved to `dbt_project.yml`. | Tooling gap |
| 5 | Billing | Athena bills every DML query at least 10 MB. A dbt build is dozens of small queries. | Measured on every run by `compare/engines.py` (hypothesis 2 of ADR 0001). | Pricing model |
| 6 | dbt contract | An enforced contract checks column names and types. Most types are written the same on both engines, but `hour_utc` is `timestamp` on DuckDB and `timestamp(6)` on Iceberg in Athena. | `data_type` chosen by target in `marts.yml`. Verified on DuckDB: a wrong type fails the build. Athena pending. | Engine difference |
| 7 | CI identity | First AWS run failed: `Not authorized to perform sts:AssumeRoleWithWebIdentity`. New repositories get an OIDC subject with immutable owner and repository ids (`repo:owner@id/repo@id:...`); the trust policy expected names only. | Trust policy matches the id-based subject ([ADR 0002](adr/0002-aws-bootstrap.md)). Safer: a repository recreated under the same name cannot assume the role. | Platform change |
