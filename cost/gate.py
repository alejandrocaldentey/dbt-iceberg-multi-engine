"""Decide what happens to a query once it has an estimate (ADR 0005).

The agent cannot change these limits: they are read from the environment of the process that
runs the tools, not from anything the model sends.
"""

from __future__ import annotations

from dataclasses import dataclass

from cost.estimate import Estimate

APPROVAL_ABOVE_USD = 0.01  # decision of 18 Dec 2026: about 2 GB scanned in Athena
MONTHLY_BUDGET_USD = 1.0


@dataclass
class Decision:
    action: str  # "run" | "ask_person" | "refuse"
    engine: str  # "athena" | "duckdb"
    usd: float
    reason: str


def decide(
    est: Estimate,
    spent_this_month_usd: float,
    approval_above_usd: float = APPROVAL_ABOVE_USD,
    monthly_budget_usd: float = MONTHLY_BUDGET_USD,
) -> Decision:
    athena, duck = est.athena_usd, est.duckdb_remote_usd
    engine, usd = ("duckdb", duck) if duck < athena else ("athena", athena)
    if spent_this_month_usd + usd > monthly_budget_usd:
        return Decision(
            "refuse", engine, usd, f"would pass the monthly budget of USD {monthly_budget_usd:.2f}"
        )
    if usd > approval_above_usd:
        return Decision(
            "ask_person",
            engine,
            usd,
            f"USD {usd:.4f} is above the USD {approval_above_usd:.2f} that runs alone",
        )
    return Decision("run", engine, usd, "within limits; cheaper engine chosen")
