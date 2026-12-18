# dbt + Apache Iceberg on AWS: is the query engine a commodity?

> **Status: ✅ runs every day on live data, and still growing.** Case 2 of an innovation series on data architectures. Both
> engines run on every main build against live data (2024 to today) and are diffed row by row.
>
> Previous case: [fabric-lakehouse-food-prices](https://github.com/alejandrocaldentey/fabric-lakehouse-food-prices)
> (Microsoft Fabric) and its [dashboard](https://github.com/alejandrocaldentey/fabric-lakehouse-food-prices-dashboard).

## The question

**If tables live in an open format, does it still matter which engine runs your dbt project?**

One dbt project, the same raw data, two engines: **DuckDB** (embedded, free, runs in CI) and
**Amazon Athena** (serverless, pay per byte scanned) writing Apache Iceberg tables into
**Amazon S3 Tables**. Every main-branch run diffs the two outputs row by row and reports speed and
cost. See the thesis and hypotheses in [ADR 0001](docs/adr/0001-engine-portability-on-iceberg.md).

The business vehicle: **when wind and sun cover more of the load, how much cheaper is power, and
which hours should an energy-intensive plant shift its consumption to?**

## Results so far (7 Dec 2026, full history 2024-01-01 → 2026-12-06)

| | DuckDB (CI runner) | Amazon Athena → S3 Tables |
|---|---|---|
| Marts identical? | reference | ✅ 4 of 4 (127,896 hourly rows), exact on keys and discrete columns, floats within 1e-9 |
| `dbt build` time | **7.5 s** | 45.0 s |
| Cost per run | USD 0 | **USD 0.00086**: 27 queries, 52 MB scanned, **180 MB billed** |

What the numbers say about the three hypotheses of [ADR 0001](docs/adr/0001-engine-portability-on-iceberg.md):

1. **Parity — yes, with a condition.** The first full-history comparison *failed*: same SQL, same
   data, 129 vs 128 negative-price hours, because the engines add floats in a different order.
   Parity holds once values are rounded where they are born and ranks are not materialised
   ([finding #9](docs/engine-differences.md)). "Portable SQL" is not the same as "portable results".
2. **Cost — confirmed.** At this size 71% of Athena's bill is the 10 MB minimum per query (99% on a
   7-day run). The bill follows the number of queries dbt sends, not the data.
3. **Friction — partly refuted.** Engine-specific SQL fits in one macro file, but the tooling around
   it did not: catalogs.yml, namespaces, table locations and OIDC subjects took more work than the SQL
   ([9 findings](docs/engine-differences.md)).
4. **Both engines writing — yes, on the first try (9 Dec 2026).** Until now only Athena wrote and DuckDB
   read. DuckDB 2.0.1 now also writes the 4 marts into the same S3 Tables bucket (1.6-2.6 s each)
   and Athena reads them back with the same row counts and column sums, 4 of 4
   ([`compare/two_writers.py`](compare/two_writers.py)). The catch is the schema, not the data: one
   column came out as `decimal(38,0)` from DuckDB and `bigint` from Athena ([finding #10](docs/engine-differences.md)).

## Why this stack

| Layer | Choice | Why | Main alternative and why not |
|---|---|---|---|
| Table format | **Apache Iceberg** | Open spec that turns Parquet files into real tables (transactions, schema evolution, time travel) readable by many engines. The format AWS, Snowflake, Google and Databricks all support | Delta Lake: used in case 1 (Fabric), strongest inside the Databricks/Microsoft ecosystem |
| Storage + catalog | **Amazon S3 Tables** | Managed Iceberg: AWS runs compaction and snapshot clean-up | Self-managed Iceberg on S3 + Glue: same format, but table maintenance is on you |
| Prod engine | **Amazon Athena** | Serverless, zero idle cost, pay per byte scanned | Glue/Spark or EMR: start-up time and per-hour minimums are heavy for a small daily load |
| Dev/CI engine | **DuckDB** | Free, embedded, runs the same SQL on a CI runner with no cloud access | Running Athena on every pull request: costs money and needs cloud credentials |
| Transformation | **dbt** | Versioned SQL, tests and lineage that run unchanged on both engines; asked for in about 20% of data job offers we track | Plain SQL scripts or stored procedures: no tests, no lineage, tied to one engine |
| Infra + CI | **CloudFormation + GitHub Actions (OIDC)** | One stack, no stored AWS keys | Terraform: better for many environments, overkill for one stack |

Why two engines at all: the case asks whether the engine still matters once tables are open.
You can only answer that by running both on the same data and diffing the result. In a real
team the pattern is the same minus the duplicate prod build: DuckDB for development and tests,
the cloud engine for production.

## Architecture

```mermaid
flowchart LR
    subgraph Sources[Public APIs, live]
        EC[Energy-Charts / Fraunhofer ISE<br/>generation, load, day-ahead prices]
        OM[Open-Meteo<br/>hourly weather]
    end
    EC & OM --> ING[ingestion/run.py<br/>licence filter, append-only Parquet]
    ING --> RAW[(S3 raw bucket)]
    subgraph dbt[One dbt project]
        ATH[Athena target]
        DDB[DuckDB target]
    end
    RAW --> ATH --> S3T[(S3 Tables<br/>Iceberg: athena_core, athena_marts)]
    RAW --> DDB --> LOC[(DuckDB file on the runner)]
    S3T -. read by DuckDB through the Iceberg REST catalog .-> CMP[compare/engines.py<br/>parity, speed, cost]
    LOC --> CMP
    GH[GitHub Actions<br/>PR: DuckDB only, no cloud<br/>main: OIDC role, both engines] -.-> ING
```

## Is it ready for an AI agent?

An agent is only as reliable as the architecture under it. Every case in
[my portfolio](https://github.com/alejandrocaldentey) is checked against the same five layers.

| Layer | Status | In this repository |
|---|---|---|
| **1. Tested data** | ✅ | dbt tests on every published table, and the two engines are compared row by row every day |
| **2. Certified metrics** | 🟡 | The main table has an enforced contract; the metrics have no catalogue yet |
| **3. Tools for the agent** | 🟡 | The cost gate estimates a query from Iceberg metadata and picks the engine before it runs ([`cost/`](cost)); the agent that uses it is not built yet |
| **4. Measured agent** | 🟡 | The gate is measured against the Athena bill: exact on every probe that costs money ([cost.md](docs/cost.md)); the agent itself is not measured yet |
| **5. A person decides** | ✅ | Above USD 0.01 a query waits for a person; past USD 1 a month the agent is refused; at the AWS budget a deny policy cuts the CI role off until a person reverses it ([bootstrap](infra/bootstrap.yaml)) |

✅ works · 🟡 in part · ⚪ designed only

**Why it matters here:** an agent that writes SQL can spend money in seconds. This case is about the
architecture that keeps that bill under control.

## Decisions

| ADR | Decision | Status |
|---|---|---|
| [0001](docs/adr/0001-engine-portability-on-iceberg.md) | One dbt project, two engines, the same Iceberg tables | Accepted (9 Dec 2026) |
| [0002](docs/adr/0002-aws-bootstrap.md) | AWS bootstrap as one CloudFormation stack, OIDC for CI, S3 Tables in IAM mode | Accepted (9 Dec 2026) |
| [0003](docs/adr/0003-append-only-raw-rolling-window.md) | Append-only raw, rolling window, latest value wins in staging | Accepted (9 Dec 2026) |
| [0004](docs/adr/0004-licence-aware-ingestion.md) | Licence-aware ingestion: only openly licensed prices are published | Accepted (9 Dec 2026) |
| [0005](docs/adr/0005-cost-gate-for-the-agent.md) | A cost gate that estimates every agent query from Iceberg metadata before it runs | Proposed |

What broke when swapping engines so far: [engine-differences.md](docs/engine-differences.md).
Cost model and guardrails: [cost.md](docs/cost.md).

## Still open

- **A visual demo** of the results.
- **Storage cost**, measured from the first full month of billing (January 2027).

## Run it locally (no cloud)

```bash
pip install -e ".[dev]"
python -m ingestion.run --mode window --out data/raw --countries de fr
cd transform && DBT_PROFILES_DIR=. dbt build --target duckdb
```

## Data and licences

- Generation and load: [Energy-Charts](https://energy-charts.info) (Fraunhofer ISE), CC BY 4.0.
- Day-ahead prices: Energy-Charts, CC BY 4.0 from Bundesnetzagentur | SMARD.de for DE-LU, FR, NL,
  PL and AT. Zones with a closed licence (e.g. Spain) are dropped at ingestion ([ADR 0004](docs/adr/0004-licence-aware-ingestion.md)).
- Weather: [Open-Meteo](https://open-meteo.com), CC BY 4.0, non-commercial use.
- `tests/fixtures/raw` holds one week for two countries so pull requests run offline. Every published
  result comes from live ingestion.
