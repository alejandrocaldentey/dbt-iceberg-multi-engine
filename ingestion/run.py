"""Land raw data as Parquet, locally or in S3.

    python -m ingestion.run --mode backfill --out data/raw
    python -m ingestion.run --mode window   --out s3://<lake-bucket>/raw

Raw is append-only: every run writes new files and staging keeps the latest ingested value per
key (ADR 0003). Licence decisions for prices are written next to the data (ADR 0004).
"""

from __future__ import annotations

import argparse
import io
import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from ingestion import energy_charts, open_meteo

CONFIG = yaml.safe_load((Path(__file__).parent / "config.yaml").read_text())

SCHEMAS = {
    "power": pa.schema(
        [
            ("country", pa.string()),
            ("ts_epoch", pa.int64()),
            ("production_type", pa.string()),
            ("value", pa.float64()),
            ("ingested_at", pa.string()),
        ]
    ),
    "price": pa.schema(
        [
            ("country", pa.string()),
            ("bzn", pa.string()),
            ("ts_epoch", pa.int64()),
            ("eur_mwh", pa.float64()),
            ("licence", pa.string()),
            ("ingested_at", pa.string()),
        ]
    ),
    "weather": pa.schema(
        [
            ("country", pa.string()),
            ("lat", pa.float64()),
            ("lon", pa.float64()),
            ("ts_epoch", pa.int64()),
            *[(v, pa.float64()) for v in CONFIG["weather_variables"]],
            ("ingested_at", pa.string()),
        ]
    ),
}


def chunks(start: date, end: date) -> list[tuple[str, str]]:
    """Calendar-year chunks: one API call per country and year keeps us inside rate limits."""
    out, cur = [], start
    while cur <= end:
        stop = min(date(cur.year, 12, 31), end)
        out.append((cur.isoformat(), stop.isoformat()))
        cur = stop + timedelta(days=1)
    return out


def write(rows: list[dict], dataset: str, out: str, tag: str) -> str:
    table = pa.Table.from_pylist(rows, schema=SCHEMAS[dataset])
    name = f"{dataset}/{dataset}_{tag}.parquet"
    if out.startswith("s3://"):
        import boto3

        bucket, _, prefix = out[5:].partition("/")
        buf = io.BytesIO()
        pq.write_table(table, buf, compression="zstd")
        key = f"{prefix.rstrip('/')}/{name}" if prefix else name
        boto3.client("s3").put_object(Bucket=bucket, Key=key, Body=buf.getvalue())
        return f"s3://{bucket}/{key}"
    path = Path(out) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")
    return str(path)


def run(mode: str, out: str, countries: list[str] | None = None, end: date | None = None) -> dict:
    end = end or (datetime.now(UTC).date() - timedelta(days=1))
    start = (
        date.fromisoformat(CONFIG["backfill_start"])
        if mode == "backfill"
        else end - timedelta(days=CONFIG["rolling_window_days"] - 1)
    )
    codes = countries or list(CONFIG["countries"])
    ingested_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    tag = f"{start}_{end}_{ingested_at.replace(':', '').replace('-', '')}"
    session = energy_charts.RateLimitedSession(CONFIG["energy_charts_min_interval_s"])

    power, price, decisions = [], [], {}
    for code in codes:
        bzn = CONFIG["countries"][code]["bzn"]
        for c_start, c_end in chunks(start, end):
            power += energy_charts.fetch_power(session, code, c_start, c_end)
            rows, decision = energy_charts.fetch_price(session, code, bzn, c_start, c_end)
            price += rows
            decisions[bzn] = decision
            print(f"{code} {c_start}..{c_end}: power={len(power)} price={len(price)}", flush=True)

    points = {c: (CONFIG["countries"][c]["lat"], CONFIG["countries"][c]["lon"]) for c in codes}
    weather = []
    for c_start, c_end in chunks(start, end):
        weather += open_meteo.fetch_weather(points, CONFIG["weather_variables"], c_start, c_end)

    for rows in (power, price, weather):
        for r in rows:
            r["ingested_at"] = ingested_at
    written = {
        "power": write(power, "power", out, tag),
        "price": write(price, "price", out, tag),
        "weather": write(weather, "weather", out, tag),
    }
    report = {
        "mode": mode,
        "start": str(start),
        "end": str(end),
        "ingested_at": ingested_at,
        "rows": {"power": len(power), "price": len(price), "weather": len(weather)},
        "files": written,
        "price_licences": list(decisions.values()),
    }
    Path(os.environ.get("INGEST_REPORT", "target/ingest_report.json")).parent.mkdir(
        parents=True, exist_ok=True
    )
    Path(os.environ.get("INGEST_REPORT", "target/ingest_report.json")).write_text(
        json.dumps(report, indent=2)
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["backfill", "window"], default="window")
    parser.add_argument("--out", default="data/raw")
    parser.add_argument("--countries", nargs="*")
    parser.add_argument("--end", type=date.fromisoformat)
    args = parser.parse_args()
    report = run(args.mode, args.out, args.countries, args.end)
    print(json.dumps({k: v for k, v in report.items() if k != "files"}, indent=2))


if __name__ == "__main__":
    main()
