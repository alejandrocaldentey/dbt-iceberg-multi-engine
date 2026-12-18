"""What the agent has already spent this month, read from AWS, not remembered (ADR 0005).

The agent runs its queries in its own Athena workgroup, so its spend is that workgroup's billed
bytes since the first day of the month. Nothing the model says can change this number.
"""

from __future__ import annotations

from datetime import UTC, datetime

from cost.prices import ATHENA_USD_PER_TB, TB, athena_billed_bytes


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def spent_usd(queries: list[dict]) -> float:
    """Billed USD of the queries Athena charges for (https://aws.amazon.com/athena/pricing/).

    DDL and failed queries are free; a cancelled query is billed for what it scanned before it
    stopped, so it counts. Counting it is the safe side for a budget.
    """
    billed = sum(
        athena_billed_bytes(q["scanned_bytes"])
        for q in queries
        if q["statement_type"] == "DML" and q.get("state") != "FAILED" and q["scanned_bytes"] > 0
    )
    return billed / TB * ATHENA_USD_PER_TB


def spent_this_month_usd(workgroup: str, region: str, now: datetime | None = None) -> float:
    from compare.engines import athena_queries

    return spent_usd(athena_queries(workgroup, month_start(now), region))
