# dbt + Apache Iceberg on AWS: is the query engine a commodity?

> **Status: 🚧 work in progress.** Case 2 of an innovation series on data architectures.

One dbt project, the same Iceberg tables in Amazon S3 Tables, two engines: **DuckDB** (free, runs in CI) and **Amazon Athena** (serverless, pay per byte scanned). We measure cost, speed, parity of results and what breaks when you swap the engine.

Data: European electricity generation, day-ahead prices and weather from public APIs (Energy-Charts / Fraunhofer ISE, Open-Meteo).

Infrastructure is one CloudFormation stack: see [infra/README.md](infra/README.md).
