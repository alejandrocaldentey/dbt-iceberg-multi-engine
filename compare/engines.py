"""Compare the two engines on the same run (ADR 0001).

1. Parity: DuckDB attaches the S3 Tables bucket as an Iceberg REST catalog, reads the marts that
   Athena wrote, and diffs them row by row against the marts it built itself from the same raw data.
2. Speed: dbt run_results.json of each engine.
3. Cost: every Athena query of the run, with the bytes AWS bills (10 MB minimum per DML query).

    python -m compare.engines --since 2026-12-06T13:00:00Z --out results
"""

from __future__ import annotations

import argparse
import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path

import duckdb

MARTS = ["fct_energy_hourly", "mart_price_by_renewables", "mart_merit_order", "mart_cheapest_hours"]
MB = 1024 * 1024
ATHENA_USD_PER_TB = 5.0  # https://aws.amazon.com/athena/pricing/ (checked 2026-12-06)
MIN_BILLED_BYTES = 10 * MB


def billed_bytes(scanned: int, statement_type: str) -> int:
    """Athena bills DML per MB scanned, rounded up, 10 MB minimum. DDL and failed queries are free."""
    if statement_type != "DML":
        return 0
    return max(MIN_BILLED_BYTES, math.ceil(scanned / MB) * MB)


def athena_queries(workgroup: str, since: datetime, region: str) -> list[dict]:
    import boto3

    client = boto3.client("athena", region_name=region)
    ids: list[str] = []
    for page in client.get_paginator("list_query_executions").paginate(WorkGroup=workgroup):
        ids += page["QueryExecutionIds"]
        if len(ids) > 2000:
            break
    out = []
    for i in range(0, len(ids), 50):
        for q in client.batch_get_query_execution(QueryExecutionIds=ids[i : i + 50])[
            "QueryExecutions"
        ]:
            submitted = q["Status"].get("SubmissionDateTime")
            if not submitted or submitted < since:
                continue
            stats = q.get("Statistics", {})
            out.append(
                {
                    "state": q["Status"]["State"],
                    "statement_type": q.get("StatementType", "UNKNOWN"),
                    "scanned_bytes": stats.get("DataScannedInBytes", 0),
                    "engine_ms": stats.get("EngineExecutionTimeInMillis", 0),
                }
            )
    return out


def athena_cost(queries: list[dict]) -> dict:
    ok = [q for q in queries if q["state"] == "SUCCEEDED"]
    billed = sum(billed_bytes(q["scanned_bytes"], q["statement_type"]) for q in ok)
    scanned = sum(q["scanned_bytes"] for q in ok)
    dml = [q for q in ok if q["statement_type"] == "DML"]
    return {
        "queries": len(queries),
        "dml_queries": len(dml),
        "scanned_mb": round(scanned / MB, 2),
        "billed_mb": round(billed / MB, 2),
        "share_of_bill_from_10mb_minimum": round(1 - scanned / billed, 3) if billed else None,
        "usd": round(billed / 1024**4 * ATHENA_USD_PER_TB, 6),
        "engine_seconds": round(sum(q["engine_ms"] for q in ok) / 1000, 1),
    }


def safe_athena_cost(workgroup: str, since: datetime, region: str) -> dict:
    """Cost is reported, never allowed to hide a parity result."""
    try:
        return athena_cost(athena_queries(workgroup, since, region))
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "usd": None}


def dbt_timing(run_results: Path) -> dict:
    data = json.loads(run_results.read_text())
    return {
        "elapsed_s": round(data["elapsed_time"], 1),
        "nodes": len(data["results"]),
        "failures": sum(r["status"] in ("error", "fail") for r in data["results"]),
    }


def compare_tables(con, local_schema: str, remote_schema: str) -> dict:
    """Row-by-row diff of every mart in two schemas of one DuckDB connection."""
    report = {}
    for table in MARTS:
        local = f"{local_schema}.{table}"
        remote = f"{remote_schema}.{table}"
        cols = [
            (r[0], r[1])
            for r in con.execute(f"describe {local}").fetchall()
            if r[0] != "hour_utc"  # compared through hour_epoch; timestamp types differ by engine
        ]
        numeric = ("DOUBLE", "FLOAT", "REAL")
        exprs = ", ".join(
            f"round(cast({c} as double), 6) as {c}"
            if t.upper() in numeric or t.upper().startswith("DECIMAL")
            else f"cast({c} as varchar) as {c}"
            for c, t in cols
        )

        def count(sql: str) -> int:
            return con.execute(sql).fetchone()[0]

        n_local = count(f"select count(*) from {local}")
        n_remote = count(f"select count(*) from {remote}")
        only_local = count(
            f"select count(*) from (select {exprs} from {local} except select {exprs} from {remote})"
        )
        only_remote = count(
            f"select count(*) from (select {exprs} from {remote} except select {exprs} from {local})"
        )
        sample = {}
        if only_local or only_remote:
            sample = {
                "duckdb": con.execute(
                    f"select {exprs} from {local} except select {exprs} from {remote} limit 3"
                ).fetchall(),
                "athena": con.execute(
                    f"select {exprs} from {remote} except select {exprs} from {local} limit 3"
                ).fetchall(),
                "columns": [c for c, _ in cols],
            }
        report[table] = {
            "sample_differences": {
                k: [list(map(str, r)) for r in v] if k != "columns" else v
                for k, v in sample.items()
            },
            "rows_duckdb": n_local,
            "rows_athena": n_remote,
            "rows_only_in_duckdb": only_local,
            "rows_only_in_athena": only_remote,
            "identical": n_local == n_remote and only_local == 0 and only_remote == 0,
        }
    return report


def parity(duckdb_path: str, table_bucket_arn: str, athena_namespace: str, local_schema: str):
    """DuckDB reads Athena's Iceberg tables in S3 Tables and diffs them with its own marts."""
    con = duckdb.connect(duckdb_path, read_only=True)
    for ext in ("aws", "httpfs", "iceberg"):
        con.install_extension(ext)
        con.load_extension(ext)
    con.execute("create secret (type s3, provider credential_chain)")
    con.execute(
        f"attach '{table_bucket_arn}' as lake (type iceberg, endpoint_type s3_tables, read_only)"
    )
    return compare_tables(con, local_schema, f"lake.{athena_namespace}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--since", required=True, help="ISO time the run started (UTC)")
    p.add_argument("--out", default="results")
    p.add_argument("--duckdb-path", default="transform/target/aws.duckdb")
    p.add_argument("--athena-namespace", default="athena_marts")
    p.add_argument("--local-schema", default="duckdb_marts")
    args = p.parse_args()

    region = os.environ.get("AWS_REGION", "eu-west-1")
    account = os.environ["AWS_ACCOUNT_ID"]
    arn = f"arn:aws:s3tables:{region}:{account}:bucket/{os.environ.get('TABLE_BUCKET', 'dbt-iceberg-me-tables')}"
    since = datetime.fromisoformat(args.since).astimezone(UTC)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    result = {
        "run_started": args.since,
        "parity": parity(args.duckdb_path, arn, args.athena_namespace, args.local_schema),
        "athena": {
            "dbt": dbt_timing(out / "run_results_athena.json"),
            "cost": safe_athena_cost(
                os.environ.get("ATHENA_WORKGROUP", "dbt-iceberg-me"), since, region
            ),
        },
        "duckdb": {"dbt": dbt_timing(out / "run_results_duckdb.json"), "cost": {"usd": 0.0}},
    }
    (out / "engine_comparison.json").write_text(json.dumps(result, indent=2))
    lines = [
        "## Engine comparison",
        "",
        "| Table | DuckDB rows | Athena rows | Identical |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {t} | {r['rows_duckdb']} | {r['rows_athena']} | {'✅' if r['identical'] else '❌'} |"
        for t, r in result["parity"].items()
    ]
    a, d = result["athena"], result["duckdb"]
    lines += [
        "",
        f"- dbt build: Athena {a['dbt']['elapsed_s']} s vs DuckDB {d['dbt']['elapsed_s']} s",
        (
            f"- Athena: {a['cost']['queries']} queries, {a['cost']['scanned_mb']} MB scanned, "
            f"{a['cost']['billed_mb']} MB billed, USD {a['cost']['usd']}"
            if "error" not in a["cost"]
            else f"- Athena cost not available: {a['cost']['error']}"
        ),
    ]
    for t, r in result["parity"].items():
        if not r["identical"] and r.get("sample_differences"):
            lines += ["", f"<details><summary>{t}: sample differences</summary>", "", "```"]
            lines += [", ".join(r["sample_differences"]["columns"])]
            lines += ["duckdb: " + ", ".join(row) for row in r["sample_differences"]["duckdb"]]
            lines += ["athena: " + ", ".join(row) for row in r["sample_differences"]["athena"]]
            lines += ["```", "</details>"]
    summary = "\n".join(lines)
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(summary + "\n")
    if not all(r["identical"] for r in result["parity"].values()):
        raise SystemExit("Engines disagree: see engine_comparison.json")


if __name__ == "__main__":
    main()
