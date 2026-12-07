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

## Measured (7 Dec 2026)

| Run | Athena queries | Scanned | Billed | Share of bill from the 10 MB minimum | USD |
|---|---|---|---|---|---|
| 7-day window | 27 | 1.8 MB | 180 MB | 99% | 0.00086 |
| Full history 2024-2026 | 27 | 52 MB | 180 MB | 71% | 0.00086 |

A daily run costs about USD 0.03 a month in Athena. Storage and S3 Tables maintenance are read
from Cost Explorer once the first month closes.
