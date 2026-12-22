# ADR 0005 — A cost gate that estimates every agent query before it runs

- **Status:** Proposed
- **Date:** 2026-12-18
- **Deciders:** Alejandro Caldentey

## Context

Layer 3 and 4 of the portfolio ("tools for the agent", "measured agent") are still missing here.
An agent that writes SQL against a pay-per-scan engine can spend money in seconds, and the only
hard limit today, Athena's per-query scan cutoff, acts **while** the query runs, not before it.

Three facts shaped the design (sources checked on 18 Dec 2026):

- Iceberg manifests store, for every data file, the bytes each column takes and its min/max
  values (`column_sizes`, field 108 of the table spec). The scan can be sized from metadata alone.
- Athena `EXPLAIN` is free but returns no byte count; `EXPLAIN ANALYZE` does, but it runs the
  query and is billed ([AWS docs](https://docs.aws.amazon.com/athena/latest/ug/athena-explain-statement.html)).
- DuckDB is free only on local files. Reading S3 from outside AWS pays data transfer out, USD 0.09
  per GB after the first 100 GB a month ([S3 pricing](https://aws.amazon.com/s3/pricing/)), which
  is 18 times Athena's USD 5 per TB. "Free DuckDB" is the expensive engine for big remote scans.

The real data is about 52 MB, so almost every Athena query pays the 10 MB minimum and no choice
the agent makes would change the bill. A synthetic, clearly labelled table of about 5 GB is added
so that the choices matter.

## Decision (signed choices of 18 Dec 2026)

1. **The agent answers energy questions with SQL, and every query passes a cost gate.** The gate is
   a separate tool, so it can also review SQL written by people.
2. **The estimate comes from Iceberg metadata** (`cost/estimate.py`): parse the SQL, refuse anything
   but one read-only query, find the columns used per table, turn simple filters into an Iceberg
   row filter to drop files, add up the used columns' bytes in the files left. Filters it cannot
   translate are ignored, so file pruning can only be over-estimated.
3. **Engine choice by price:** Athena or DuckDB-over-S3, whichever is cheaper for that estimate.
4. **A person approves above USD 0.01 per query** (about 2 GB in Athena); the agent has a monthly
   budget of USD 1 and is refused beyond it (`cost/gate.py`). The limits live in the process that
   runs the tools; the model cannot send new ones.

## How it is measured (layer 4)

Every query the agent runs is logged with the estimate and what AWS billed. The score is the error
of the estimate, query by query, and whether any query ran above the limit without approval
(target: none).

## Consequences

- No engine is needed to price a query, so the gate also works in CI and for SQL review.
- The estimate does not see Parquet row groups, which Athena can skip inside a file; it will tend to
  over-estimate selective filters on unsorted data. The measurement will say by how much.
- A `WHERE` prunes files only in a simple one-table query; a table read twice (self-join, `UNION`,
  a CTE used twice) is charged twice. Safe, possibly pessimistic.
- A bare `SELECT ... LIMIT n` is a preview: it reads one data file and no engine, so its price is
  known from the metadata before it runs.
- The person approves through the client (MCP elicitation). The answer is not a tool argument, and
  a client that cannot ask gets nothing run.
- The agent's tools run queries in Athena only for now; DuckDB over S3 (point 3) is not wired.
- The synthetic table costs about USD 0.15 a month to store and about USD 0.03 per full Athena scan.
