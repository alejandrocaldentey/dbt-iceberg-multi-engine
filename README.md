# dbt + Apache Iceberg on AWS: is the query engine a commodity?

> **Status: 🚧 work in progress.** Case 2 of an innovation series on data architectures. The DuckDB
> path runs in CI; the AWS path (Athena + S3 Tables) is being deployed.

## The question

**If tables live in an open format, does it still matter which engine runs your dbt project?**

One dbt project, the same raw data, two engines: **DuckDB** (embedded, free, runs in CI) and
**Amazon Athena** (serverless, pay per byte scanned) writing Apache Iceberg tables into
**Amazon S3 Tables**. Every main-branch run diffs the two outputs row by row and reports speed and
cost. See the thesis and hypotheses in [ADR 0001](docs/adr/0001-engine-portability-on-iceberg.md).

The business vehicle: **when wind and sun cover more of the load, how much cheaper is power, and
which hours should an energy-intensive plant shift its consumption to?**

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
