"""Decide what happens to a query once it has an estimate (ADR 0005).

The agent cannot change these limits: they are read from the environment of the process that
runs the tools, not from anything the model sends.
"""

from __future__ import annotations

from dataclasses import dataclass

from cost.estimate import Estimate
from cost.prices import duckdb_remote_usd

APPROVAL_ABOVE_USD = 0.01  # decision of 18 Dec 2026: about 2 GB scanned in Athena
MONTHLY_BUDGET_USD = 1.0


@dataclass
class Decision:
    action: str  # "run" | "ask_person" | "refuse"
    engine: str  # "athena" | "duckdb" | "preview"
    usd: float
    reason: str


def decide(
    est: Estimate,
    spent_this_month_usd: float,
    approval_above_usd: float = APPROVAL_ABOVE_USD,
    monthly_budget_usd: float = MONTHLY_BUDGET_USD,
    engines: tuple[str, ...] = ("athena", "duckdb"),
) -> Decision:
    """`engines` are the ones the caller can actually run; the cheapest of them is chosen."""
    prices = {"athena": est.athena_usd, "duckdb": est.duckdb_remote_usd}
    engine = min(engines, key=prices.__getitem__)
    return _within_limits(
        engine, prices[engine], spent_this_month_usd, approval_above_usd, monthly_budget_usd
    )


def decide_preview(
    est: Estimate,
    spent_this_month_usd: float,
    approval_above_usd: float = APPROVAL_ABOVE_USD,
    monthly_budget_usd: float = MONTHLY_BUDGET_USD,
) -> Decision:
    """A preview reads at most one data file out of AWS, so it pays the download of that file."""
    usd = duckdb_remote_usd(est.preview.bytes)
    return _within_limits(
        "preview", usd, spent_this_month_usd, approval_above_usd, monthly_budget_usd
    )


def _within_limits(
    engine: str,
    usd: float,
    spent_this_month_usd: float,
    approval_above_usd: float,
    monthly_budget_usd: float,
) -> Decision:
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
