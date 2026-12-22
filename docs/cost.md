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

## Cost gate: estimate against bill (18 Dec 2026, ADR 0005)

Eight probe queries ([`cost/probes.yaml`](../cost/probes.yaml)) on the synthetic table
`synthetic.plant_energy_hourly` (310 million rows, 3.4 GB, 96 files, labelled synthetic) and one
real mart. Each was estimated from Iceberg metadata, passed through the gate, and run in the
agent's own Athena workgroup only if the gate allowed it. Workflow `cost-measure`.

| Probe | What it tests | Estimated MB | Gate | Athena scanned MB | Estimate / actual |
|---|---|---|---|---|---|
| P1 | one column, one country (partition pruning: 19 of 96 files) | 0.4 | run | 0.3 | 1.63 |
| P2 | P1 plus a year filter | 0.7 | run | 0.6 | 1.29 |
| P3 | a small column over the whole table | 585.9 | run | 585.9 | 1.00 |
| P4 | two columns, two countries (29 of 96 files) | 244.6 | run | 244.4 | 1.00 |
| P5 | `SELECT *` with `LIMIT 10` | 3,456.8 | **asked a person**, not run | | |
| P6 | count only | 0.2 | run | 0.0 | |
| P7 | the real mart | 0.0 | run | 0.0 | 1.00 |
| P8 | three numeric columns over everything | 1,913.1 | run | 1,913.1 | 1.00 |

What it says:

- **On the queries that cost money the estimate is exact** (P3, P4, P8): Iceberg's column sizes are
  what Athena reads. Every probe landed in the same billing step as its estimate.
- **It only errs high, and only where it does not matter**: on sub-megabyte scans (P1, P2, P6),
  which pay the 10 MB minimum either way.
- **Its known blind spot is `LIMIT`** (P5): Athena stops after a few rows, the estimate charges
  every file, so the gate asks a person for a query that would cost almost nothing. Safe, but it
  costs a person's time. Not fixed yet.
- **The monthly counter reads AWS**: before the second run it read USD 0.012 already spent by the
  first, which is what the two runs of probes cost.
- **A first run measured nothing** for four probes: they filtered on `'ES'` and the data uses `'es'`.
  Estimate and Athena agreed on zero bytes, which was right, and useless. Probes are data too.

## What the probes missed (22 Dec 2026)

The eight probes were all simple queries. Reviewing the gate before giving it to an agent showed
that other shapes were priced too low, and would have run without asking. Reproduced on a local
Iceberg table, fixed, and covered by tests in [`tests/test_cost_gate.py`](../tests/test_cost_gate.py):

| Query shape | Estimated before | Now |
|---|---|---|
| A CTE with the same name as the table it reads | 0 bytes | the full scan |
| The same table three times with `UNION ALL` | one scan | three scans |
| Self-join with a filter on one side | both sides pruned | nothing pruned, both charged |

`LIMIT` previews no longer go to Athena: they read one data file, priced from its column sizes.
None of this has been measured against an AWS bill yet; the probes above have.
