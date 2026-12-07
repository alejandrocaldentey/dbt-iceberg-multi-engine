# What breaks when you swap the engine

A running log. Each entry: what happened, where the fix lives, and whether it is a real engine
difference or a tooling gap.

| # | Where | What broke | Fix | Kind |
|---|---|---|---|---|
| 1 | dbt config | dbt-athena only omits the table location in CTAS (S3 Tables rejects one: *Table location can not be specified for tables hosted in S3 table buckets*) when the model resolves to an S3 Tables **catalog integration** in `catalogs.yml`. But `catalogs.yml` is read by every adapter, and dbt-duckdb 1.11 rejects it (*Catalog type is not supported*, v1 format; v2 fails to load). | `catalogs.athena.yml` is copied into place for the Athena steps only, and `catalog_name` comes from an env var that is empty for DuckDB. First real error on AWS. | Tooling gap |
| 2 | Timestamps | Athena's `from_unixtime` returns a zoned timestamp; Iceberg on Athena wants `timestamp(6)` without zone. DuckDB's `to_timestamp` returns `TIMESTAMPTZ`. | `epoch_to_ts` macro, one line per engine. Keys use epoch integers so they match byte for byte. | Engine difference |
| 3 | S3 Tables DDL | No `ALTER TABLE ... RENAME`: dbt drops and recreates tables (no atomic swap) and cannot `--full-refresh` incremental models. | Tables, not incremental, for now ([ADR 0003](adr/0003-append-only-raw-rolling-window.md)). | Storage limitation |
| 4 | dbt config | `config(**macro())` is rejected: dbt parses inline config statically. | Engine routing moved to `dbt_project.yml`. | Tooling gap |
| 5 | Billing | Athena bills every DML query at least 10 MB. A dbt build is dozens of small queries. | Measured on every run by `compare/engines.py` (hypothesis 2 of ADR 0001). | Pricing model |
| 6 | dbt contract | An enforced contract checks column names and types. Most types are written the same on both engines, but `hour_utc` is `timestamp` on DuckDB and `timestamp(6)` on Iceberg in Athena. | `data_type` chosen by target in `marts.yml`. Verified on DuckDB: a wrong type fails the build. Athena pending. | Engine difference |
| 7 | CI identity | First AWS run failed: `Not authorized to perform sts:AssumeRoleWithWebIdentity`. New repositories get an OIDC subject with immutable owner and repository ids (`repo:owner@id/repo@id:...`); the trust policy expected names only. | Trust policy matches the id-based subject ([ADR 0002](adr/0002-aws-bootstrap.md)). Safer: a repository recreated under the same name cannot assume the role. | Platform change |
| 8 | S3 Tables namespaces | `NOT_FOUND: Schema ... athena_core not found`: dbt-athena does not create the namespace in an S3 table bucket, as it does for Glue databases. | A CI step creates the namespaces with `aws s3tables create-namespace` (idempotent). | Tooling gap |
| 9 | Results | **Same SQL, same data, different answer.** On the full 2024-2026 history `fct_energy_hourly` matched, but the marts did not. (a) France 2026, 20-30% band: 129 negative-price hours in DuckDB vs 128 in Athena, same average price: an hourly average that is mathematically 0 came out as a tiny negative number in one engine, so `price < 0` flipped. (b) Ranks of near-tied hourly averages changed between engines and between runs. (c) Rounding the averages to 4 decimals only moved the problem: 92.4572 vs 92.4573. Engines sum floats in a different order; bit-identical floats across engines are not a realistic goal. | Three rules: round where the value is born, at the business precision (hourly price, 4 decimals, so thresholds such as `< 0` are stable); never materialise a rank or band over a float aggregate (ranks moved to read time); and define parity as exact for discrete columns and within 1e-9 relative for floats, joined on the table key. | Engine difference |

## Data findings (not engine differences)

- The 2024-2026 backfill has 35 hours without load (of ~154k). The `not_null` test now warns above 0 and fails above 150 (0.1%), so a real source outage still stops the build.
