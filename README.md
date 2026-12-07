# dbt + Apache Iceberg on AWS: is the query engine a commodity?

> **Status: 🚧 work in progress.** Case 2 of an innovation series on data architectures. The DuckDB
> path runs in CI; the AWS path (Athena + S3 Tables) is being deployed.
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

## Decisions

| ADR | Decision | Status |
|---|---|---|
| [0001](docs/adr/0001-engine-portability-on-iceberg.md) | One dbt project, two engines, the same Iceberg tables | Proposed |
| [0002](docs/adr/0002-aws-bootstrap.md) | AWS bootstrap as one CloudFormation stack, OIDC for CI, S3 Tables in IAM mode | Proposed |
| [0003](docs/adr/0003-append-only-raw-rolling-window.md) | Append-only raw, rolling window, latest value wins in staging | Proposed |
| [0004](docs/adr/0004-licence-aware-ingestion.md) | Licence-aware ingestion: only openly licensed prices are published | Proposed |

What broke when swapping engines so far: [engine-differences.md](docs/engine-differences.md).
Cost model and guardrails: [cost.md](docs/cost.md).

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
