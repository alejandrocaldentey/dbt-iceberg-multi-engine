"""List prices used by the gate. Checked 2026-12-18; change them here and nowhere else."""

from __future__ import annotations

import math

MB = 1024 * 1024
GB = 1024**3
TB = 1024**4

# https://aws.amazon.com/athena/pricing/ : USD 5 per TB scanned, rounded up per MB, 10 MB minimum.
ATHENA_USD_PER_TB = 5.0
ATHENA_MIN_BYTES = 10 * MB

# https://aws.amazon.com/s3/pricing/ : data transfer out to the internet, first 10 TB, USD 0.09/GB.
# The first 100 GB a month are free across the account; the gate ignores that on purpose, so a
# query is never cheap only because the free allowance happens to be unused.
S3_EGRESS_USD_PER_GB = 0.09


def athena_billed_bytes(scanned: int) -> int:
    return max(ATHENA_MIN_BYTES, math.ceil(scanned / MB) * MB)


def athena_usd(scanned: int) -> float:
    return athena_billed_bytes(scanned) / TB * ATHENA_USD_PER_TB


def duckdb_remote_usd(scanned: int) -> float:
    """DuckDB on a machine outside AWS reading S3 Tables pays the bytes it downloads."""
    return scanned / GB * S3_EGRESS_USD_PER_GB
