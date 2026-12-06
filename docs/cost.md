# Cost

Measured, not estimated: every main-branch run writes `results/engine_comparison.json` with the
Athena queries of the run, the bytes scanned, the bytes billed and the cost in USD.

| Component | Price used | Source (checked 2026-12-06) |
|---|---|---|
| Athena SQL | USD 5 per TB scanned, rounded up per MB, 10 MB minimum per query; DDL and failed queries free | https://aws.amazon.com/athena/pricing/ |
| S3 Tables storage, requests, maintenance | Pending: measured from Cost Explorer after the first month | https://aws.amazon.com/s3/pricing/ |
| S3 raw bucket | Pending: measured from Cost Explorer after the first month | https://aws.amazon.com/s3/pricing/ |
| DuckDB on the GitHub runner | USD 0 (public repository) | https://docs.github.com/en/billing |

Guardrails: USD 10 monthly budget with alerts, and a 1 GB scan limit per Athena query.
