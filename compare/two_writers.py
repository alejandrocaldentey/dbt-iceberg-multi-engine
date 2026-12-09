"""Two writers, one catalog (follow-up to ADR 0001: can both engines write, not just read?).

So far only Athena writes into S3 Tables and DuckDB reads. This experiment flips it: DuckDB writes
its marts into the same table bucket through the Iceberg REST endpoint (namespace duckdb_written),
then Athena reads them back. For each mart it records whether the write worked, how long it took,
which types Athena sees, and whether row counts and column sums match the DuckDB source.

It is an experiment: every step is caught and reported, and the script always exits 0.

    python -m compare.two_writers --out results
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from compare.engines import KEYS, MARTS

NAMESPACE = "duckdb_written"
REL_TOL = 1e-9  # same tolerance as the parity check (engine-differences #9)
NUMERIC = ("DOUBLE", "FLOAT", "REAL", "BIGINT", "INTEGER", "SMALLINT", "HUGEINT", "TINYINT")


def numeric_columns(con, table: str) -> list[str]:
    """Non-key numeric columns of a DuckDB table: these get a checksum (sum) on both engines."""
    keys = set(KEYS.get(table.split(".")[-1], []))
    return [
        r[0]
        for r in con.execute(f"describe {table}").fetchall()
        if r[0] not in keys and (r[1].upper() in NUMERIC or r[1].upper().startswith("DECIMAL"))
    ]


def stats_sql(table: str, columns: list[str], quote: str = '"') -> str:
    """count(*) plus one sum per numeric column, the same SQL on DuckDB and Athena."""
    sums = [f"sum(cast({quote}{c}{quote} as double)) as {quote}sum_{c}{quote}" for c in columns]
    return f"select {', '.join(['count(*) as n', *sums])} from {table}"


def compare_stats(source: dict, target: dict) -> dict:
    """Exact row count; sums within REL_TOL relative (engines add floats in a different order)."""
    diffs = {}
    for k, v in source.items():
        w = target.get(k)
        if k == "n":
            ok = v == w
        elif v is None or w is None:
            ok = v is None and w is None
        else:
            ok = abs(v - w) <= REL_TOL * max(1.0, abs(v))
        if not ok:
            diffs[k] = {"duckdb_source": v, "athena": w}
    return {"identical": not diffs, "differences": diffs}


def _athena(client, sql: str, workgroup: str, staging: str) -> dict:
    qid = client.start_query_execution(
        QueryString=sql,
        WorkGroup=workgroup,
        ResultConfiguration={"OutputLocation": staging},
    )["QueryExecutionId"]
    while True:
        q = client.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = q["Status"]["State"]
        if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(1)
    if state != "SUCCEEDED":
        raise RuntimeError(q["Status"].get("StateChangeReason", state)[:400])
    res = client.get_query_results(QueryExecutionId=qid)
    meta = res["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]
    rows = res["ResultSet"]["Rows"]
    return {
        "columns": [(c["Name"], c["Type"]) for c in meta],
        "rows": [[d.get("VarCharValue") for d in r["Data"]] for r in rows[1:]],
        "scanned_bytes": q["Statistics"].get("DataScannedInBytes", 0),
        "engine_ms": q["Statistics"].get("EngineExecutionTimeInMillis", 0),
    }


def _err(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:400]


def run(duckdb_path: str, out: Path) -> dict:
    import boto3
    import duckdb

    region = os.environ.get("AWS_REGION", "eu-west-1")
    account = os.environ["AWS_ACCOUNT_ID"]
    bucket = os.environ.get("TABLE_BUCKET", "dbt-iceberg-me-tables")
    arn = f"arn:aws:s3tables:{region}:{account}:bucket/{bucket}"
    workgroup = os.environ.get("ATHENA_WORKGROUP", "dbt-iceberg-me")
    staging = f"s3://{os.environ.get('LAKE_BUCKET', 'unset')}/athena-results/two-writers/"
    s3t = boto3.client("s3tables", region_name=region)
    athena = boto3.client("athena", region_name=region)

    report: dict = {"duckdb_version": duckdb.__version__, "namespace": NAMESPACE, "tables": {}}
    try:
        s3t.create_namespace(tableBucketARN=arn, namespace=[NAMESPACE])
        report["namespace_created"] = True
    except s3t.exceptions.ConflictException:
        report["namespace_created"] = False

    con = duckdb.connect(duckdb_path, read_only=False)
    for ext in ("aws", "httpfs", "iceberg"):
        con.install_extension(ext)
        con.load_extension(ext)
    con.execute("create secret (type s3, provider credential_chain)")
    con.execute(f"attach '{arn}' as lake (type iceberg, endpoint_type s3_tables)")

    for table in MARTS:
        src = f"duckdb_marts.{table}"
        dst = f"lake.{NAMESPACE}.{table}"
        r: dict = {}
        report["tables"][table] = r
        # S3 Tables has no rename and dbt drops and recreates (engine-differences #3): same here.
        try:
            s3t.delete_table(tableBucketARN=arn, namespace=NAMESPACE, name=table)
            r["replaced_previous"] = True
        except s3t.exceptions.NotFoundException:
            r["replaced_previous"] = False
        except Exception as exc:  # noqa: BLE001
            r["delete_error"] = _err(exc)

        cols = numeric_columns(con, src)
        source = dict(
            zip(["n", *[f"sum_{c}" for c in cols]], con.execute(stats_sql(src, cols)).fetchone())
        )
        r["rows_source"] = source["n"]

        t0 = time.perf_counter()
        try:
            con.execute(f"create table {dst} as select * from {src}")
            r["write"] = "ctas"
        except Exception as ctas_exc:  # noqa: BLE001
            r["ctas_error"] = _err(ctas_exc)
            try:
                con.execute(f"create table {dst} as select * from {src} limit 0")
                con.execute(f"insert into {dst} select * from {src}")
                r["write"] = "create+insert"
            except Exception as exc:  # noqa: BLE001
                r["write"] = "failed"
                r["write_error"] = _err(exc)
                continue
        r["write_seconds"] = round(time.perf_counter() - t0, 2)
        r["rows_duckdb_readback"] = con.execute(f"select count(*) from {dst}").fetchone()[0]

        ath_table = f'"s3tablescatalog/{bucket}"."{NAMESPACE}"."{table}"'
        try:
            types = _athena(athena, f"select * from {ath_table} limit 1", workgroup, staging)
            r["athena_types"] = dict(types["columns"])
            got = _athena(athena, stats_sql(ath_table, cols), workgroup, staging)
            names = [c for c, _ in got["columns"]]
            vals = [None if v is None else float(v) for v in got["rows"][0]]
            target = dict(zip(names, vals))
            target["n"] = int(target["n"])
            r["athena_read"] = compare_stats(source, target)
            r["athena_scanned_mb"] = round(
                (types["scanned_bytes"] + got["scanned_bytes"]) / 1024 / 1024, 2
            )
        except Exception as exc:  # noqa: BLE001
            r["athena_read"] = {"identical": False, "error": _err(exc)}

    written = [t for t, r in report["tables"].items() if r.get("write") not in (None, "failed")]
    read_ok = [t for t, r in report["tables"].items() if r.get("athena_read", {}).get("identical")]
    report["summary"] = {
        "written_by_duckdb": f"{len(written)}/{len(MARTS)}",
        "read_back_identical_by_athena": f"{len(read_ok)}/{len(MARTS)}",
    }
    return report


def to_markdown(report: dict) -> str:
    lines = [
        "## Two writers: DuckDB writes to S3 Tables, Athena reads",
        f"DuckDB {report.get('duckdb_version')} · namespace `{report.get('namespace')}`",
        "",
        "| Mart | Write | Seconds | Rows | Athena read |",
        "|---|---|---|---|---|",
    ]
    for t, r in report.get("tables", {}).items():
        read = r.get("athena_read", {})
        verdict = (
            "identical" if read.get("identical") else (read.get("error") or read.get("differences"))
        )
        lines.append(
            f"| {t} | {r.get('write')} | {r.get('write_seconds', '')} | {r.get('rows_source', '')} | {verdict} |"
        )
    if "error" in report:
        lines.append(f"\nError: {report['error']}")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="results")
    p.add_argument("--duckdb-path", default="transform/target/aws.duckdb")
    args = p.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        report = run(args.duckdb_path, out)
    except Exception as exc:  # noqa: BLE001
        report = {"error": _err(exc)}
    (out / "two_writers.json").write_text(json.dumps(report, indent=2, default=str))
    md = to_markdown(report)
    print(md)
    print(json.dumps(report, indent=2, default=str))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(md + "\n")


if __name__ == "__main__":
    main()
