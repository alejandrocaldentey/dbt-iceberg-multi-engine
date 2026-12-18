"""Measure the cost gate against what Athena bills, query by query (ADR 0005, layer 4).

For each probe: estimate from Iceberg metadata, ask the gate, and run it in the agent's own Athena
workgroup only if the gate says run, or if a person approved large queries for this run
(`--approve-above-limit`, a workflow input the owner sets by hand). Then read the bytes Athena
scanned and billed and compare.

    python -m cost.measure --region eu-west-1 --table-bucket-arn arn:... --workgroup dbt-iceberg-me-agent
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import yaml

from cost.estimate import estimate
from cost.gate import decide
from cost.prices import MB, athena_billed_bytes, athena_usd

HERE = Path(__file__).parent


def run_athena(client, sql: str, workgroup: str, catalog: str, database: str) -> dict:
    qid = client.start_query_execution(
        QueryString=sql,
        WorkGroup=workgroup,
        QueryExecutionContext={"Catalog": catalog, "Database": database},
    )["QueryExecutionId"]
    while True:
        q = client.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = q["Status"]["State"]
        if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            return {
                "query_id": qid,
                "state": state,
                "error": q["Status"].get("StateChangeReason", "")[:300],
                "scanned_bytes": q.get("Statistics", {}).get("DataScannedInBytes", 0),
            }
        time.sleep(1)


def measure(probes, catalog, namespace, spent_usd, runner, approve_above_limit=False) -> list[dict]:
    out, spent = [], spent_usd
    for p in probes:
        est = estimate(p["sql"], catalog, namespace)
        d = decide(est, spent_this_month_usd=spent)
        row = {
            "id": p["id"],
            "what": p["what"],
            "estimated_mb": round(est.scanned_bytes / MB, 1),
            "estimated_usd": round(est.athena_usd, 6),
            "gate": d.action,
            "engine_chosen": d.engine,
            "files_kept": sum(t.files_kept for t in est.tables),
            "files_total": sum(t.files_total for t in est.tables),
        }
        if d.action == "run" or (d.action == "ask_person" and approve_above_limit):
            r = runner(p["sql"])
            row |= {
                "ran": True,
                "approved_by_person": d.action == "ask_person",
                "state": r["state"],
                "error": r["error"],
                "scanned_mb": round(r["scanned_bytes"] / MB, 1),
                "billed_usd": round(athena_usd(r["scanned_bytes"]), 6)
                if r["state"] != "FAILED"
                else 0,
                "estimate_over_actual": (
                    round(est.scanned_bytes / r["scanned_bytes"], 2) if r["scanned_bytes"] else None
                ),
                "same_billing": athena_billed_bytes(est.scanned_bytes)
                == athena_billed_bytes(r["scanned_bytes"]),
            }
            spent += row["billed_usd"]
        else:
            row |= {"ran": False, "reason": d.reason}
        out.append(row)
    return out


def report(rows: list[dict]) -> str:
    lines = [
        "| Probe | What | Estimated MB | Gate | Ran | Scanned MB | Estimate / actual | Billed USD |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['id']} | {r['what']} | {r['estimated_mb']} | {r['gate']} | "
            f"{'yes' if r['ran'] else 'no'} | {r.get('scanned_mb', '')} | "
            f"{r.get('estimate_over_actual', '')} | {r.get('billed_usd', '')} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    import boto3

    from cost.ledger import spent_this_month_usd
    from cost.synthetic import s3tables_catalog

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--region", default="eu-west-1")
    ap.add_argument("--table-bucket-arn", required=True)
    ap.add_argument("--workgroup", default="dbt-iceberg-me-agent")
    ap.add_argument("--approve-above-limit", action="store_true")
    ap.add_argument("--out", type=Path, default=Path("results"))
    args = ap.parse_args(argv)

    bucket = args.table_bucket_arn.rsplit("/", 1)[-1]
    catalog = s3tables_catalog(args.region, args.table_bucket_arn)
    athena = boto3.client("athena", region_name=args.region)
    probes = yaml.safe_load((HERE / "probes.yaml").read_text())["probes"]
    spent = spent_this_month_usd(args.workgroup, args.region)
    rows = measure(
        probes,
        catalog,
        "synthetic",
        spent,
        lambda sql: run_athena(
            athena, sql, args.workgroup, f"s3tablescatalog/{bucket}", "synthetic"
        ),
        args.approve_above_limit,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "cost_measure.json").write_text(
        json.dumps(
            {
                "spent_before_usd": spent,
                "approve_above_limit": args.approve_above_limit,
                "probes": rows,
            },
            indent=1,
        )
    )
    text = report(rows)
    (args.out / "cost_measure.md").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
