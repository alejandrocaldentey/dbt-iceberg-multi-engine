"""The agent's tools as an MCP server over stdio.

    python -m agent.server --table-bucket-arn arn:... --region eu-west-1

A query above the limit is put to the person through MCP elicitation: the client shows the
question, and the answer is not a tool argument, so the model cannot send it. A client without
elicitation gets "not approved".
"""

import argparse
from pathlib import Path
from typing import Annotated

import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver import Context, Elicit, ElicitationResult, Resolve
from pydantic import BaseModel

from agent.tools import Rows, Toolbox


class Approval(BaseModel):
    approve: bool = False


def build_server(box: Toolbox) -> MCPServer:
    server = MCPServer(
        "energy-lakehouse",
        instructions=(
            "Answer energy questions with read-only SQL (Athena dialect). Call list_tables first. "
            "Name tables as namespace.table. The synthetic namespace is invented data: say so."
        ),
    )

    async def ask_person(sql: str, namespace: str, ctx: Context) -> Approval | Elicit[Approval]:
        """Filled by the server, never by the model: the question goes to the person."""
        checked = await anyio.to_thread.run_sync(box.estimate_query, sql, namespace)
        elicitation = ctx.client_capabilities and ctx.client_capabilities.elicitation
        if checked.get("decision") != "ask_person" or elicitation is None:
            return Approval(approve=False)  # nothing to ask, or nobody to ask: fail closed
        return Elicit(box.question(sql, checked["usd"], checked["reason"]), Approval)

    @server.tool()
    def list_tables() -> list[dict]:
        """Tables the agent can read, with columns, rows and size. Free."""
        return box.list_tables()

    @server.tool()
    def estimate_query(sql: str, namespace: str = "athena_marts") -> dict:
        """What a query would scan and cost, and whether it would run alone. Runs nothing. Free."""
        return box.estimate_query(sql, namespace)

    @server.tool()
    def run_query(
        sql: str,
        approval: Annotated[ElicitationResult[Approval], Resolve(ask_person)],
        namespace: str = "athena_marts",
    ) -> dict:
        """Run one read-only query behind the cost gate. A person is asked above the limit."""
        yes = approval.action == "accept" and approval.data.approve
        return box.run_query(sql, namespace, approve=lambda _question: yes)

    return server


def athena_runner(region: str, workgroup: str, catalog: str):
    import boto3

    from cost.measure import run_athena

    client = boto3.client("athena", region_name=region)

    def run(sql: str, namespace: str) -> Rows:
        r = run_athena(client, sql, workgroup, catalog, namespace)
        if r["state"] != "SUCCEEDED":
            return Rows([], [], r["scanned_bytes"], r["state"], r["error"])
        page = client.get_query_results(QueryExecutionId=r["query_id"], MaxResults=102)
        values = [[c.get("VarCharValue") for c in row["Data"]] for row in page["ResultSet"]["Rows"]]
        header, rows = (values[0], values[1:]) if values else ([], [])
        return Rows(header, rows, r["scanned_bytes"])

    return run


def main(argv: list[str] | None = None) -> None:
    from cost.ledger import spent_this_month_usd
    from cost.synthetic import s3tables_catalog

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--region", default="eu-west-1")
    ap.add_argument("--table-bucket-arn", required=True)
    ap.add_argument("--workgroup", default="dbt-iceberg-me-agent")
    ap.add_argument("--log", type=Path, default=Path("results/agent_calls.jsonl"))
    args = ap.parse_args(argv)

    bucket = args.table_bucket_arn.rsplit("/", 1)[-1]
    box = Toolbox(
        s3tables_catalog(args.region, args.table_bucket_arn),
        athena_runner(args.region, args.workgroup, f"s3tablescatalog/{bucket}"),
        lambda: spent_this_month_usd(args.workgroup, args.region),
        args.log,
    )
    build_server(box).run()


if __name__ == "__main__":
    main()
