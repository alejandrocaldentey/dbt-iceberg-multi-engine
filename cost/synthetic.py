"""A synthetic table big enough for the cost gate to matter (ADR 0005, decision of 18 Dec 2026).

The real marts are about 52 MB, so every Athena query pays the 10 MB minimum and no choice the
agent makes changes the bill. This builds `synthetic.plant_energy_hourly`: the real hourly
energy facts repeated for N imaginary industrial plants, each with its own size and noise.
It is labelled synthetic in its name, its properties and every row (`is_synthetic`).

Written with PyIceberg straight into S3 Tables: uploading from the runner is free (data in),
and it avoids Athena's 100-partition limit for CREATE TABLE AS. Partitioned by country and
written in time order, so filters on country drop partitions and filters on time drop files.

    python -m cost.synthetic --plants 2400 --region eu-west-1 --table-bucket-arn arn:...
"""

from __future__ import annotations

import argparse
import json

import numpy as np
import pyarrow as pa

SECTORS = ["food", "metals", "chemicals", "paper", "ceramics"]
SOURCE_COLUMNS = [
    "country",
    "hour_epoch",
    "year",
    "month",
    "hour_of_day_utc",
    "load_mw",
    "wind_solar_share",
    "price_eur_mwh",
]


def plants_for(hours: pa.Table, first: int, count: int, seed: int = 18122026) -> pa.Table:
    """`count` plants starting at id `first`, each across every hour in `hours`."""
    n = hours.num_rows
    load = hours["load_mw"].to_numpy(zero_copy_only=False).astype("float64")
    price = hours["price_eur_mwh"].to_numpy(zero_copy_only=False).astype("float64")
    parts = []
    for pid in range(first, first + count):
        rng = np.random.default_rng(seed + pid)
        size = rng.lognormal(mean=0.0, sigma=0.6)  # plants differ in size
        flex = rng.uniform(0.05, 0.35)  # share of load a plant can move between hours
        noise = rng.normal(1.0, 0.08, n)
        consumption = np.round(np.nan_to_num(load) * 1e-4 * size * noise, 4)
        parts.append(
            pa.table(
                {
                    "plant_id": pa.array(np.full(n, pid, dtype="int32")),
                    "sector": pa.array([SECTORS[pid % len(SECTORS)]] * n),
                    "country": hours["country"],
                    "hour_epoch": hours["hour_epoch"],
                    "year": hours["year"],
                    "month": hours["month"],
                    "hour_of_day_utc": hours["hour_of_day_utc"],
                    "consumption_mwh": pa.array(consumption),
                    "flexible_mwh": pa.array(np.round(consumption * flex, 4)),
                    "energy_cost_eur": pa.array(np.round(consumption * np.nan_to_num(price), 2)),
                    "price_eur_mwh": hours["price_eur_mwh"],
                    "wind_solar_share": hours["wind_solar_share"],
                    "is_synthetic": pa.array(np.ones(n, dtype=bool)),
                }
            )
        )
    return pa.concat_tables(parts)


def s3tables_catalog(region: str, table_bucket_arn: str):
    from pyiceberg.catalog import load_catalog

    return load_catalog(
        "s3tables",
        **{
            "type": "rest",
            "uri": f"https://s3tables.{region}.amazonaws.com/iceberg",
            "warehouse": table_bucket_arn,
            "rest.sigv4-enabled": "true",
            "rest.signing-name": "s3tables",
            "rest.signing-region": region,
        },
    )


def build(catalog, plants: int, batch: int = 250, source="athena_marts.fct_energy_hourly") -> dict:
    from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
    from pyiceberg.transforms import IdentityTransform

    hours = catalog.load_table(source).scan(selected_fields=tuple(SOURCE_COLUMNS)).to_arrow()
    hours = hours.sort_by([("country", "ascending"), ("hour_epoch", "ascending")])
    try:
        catalog.create_namespace("synthetic")
    except NamespaceAlreadyExistsError:
        pass
    ident = "synthetic.plant_energy_hourly"
    try:  # S3 Tables only drops with purge (engine-differences #11)
        catalog.purge_table(ident)
    except NoSuchTableError:
        pass
    sample = plants_for(hours.slice(0, 1), 0, 1)
    table = catalog.create_table(
        ident,
        schema=sample.schema,
        properties={
            "comment": "SYNTHETIC: real hourly energy facts repeated for imaginary plants (ADR 0005)",
            "write.parquet.compression-codec": "zstd",
        },
    )
    with table.update_spec() as spec:
        spec.add_field("country", IdentityTransform(), "country")
    for country in sorted(set(hours["country"].to_pylist())):
        rows = hours.filter(pa.compute.equal(hours["country"], country))
        for first in range(0, plants, batch):
            table.append(plants_for(rows, first, min(batch, plants - first)))
    files = list(table.scan().plan_files())
    return {
        "table": ident,
        "plants": plants,
        "source_hours": hours.num_rows,
        "rows": sum(f.file.record_count for f in files),
        "files": len(files),
        "bytes": sum(f.file.file_size_in_bytes for f in files),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    # 17 bytes a row once compressed (measured locally on 18 Dec 2026): 2,400 plants x ~128k hours
    # is about 5 GB.
    ap.add_argument("--plants", type=int, default=2400)
    ap.add_argument("--region", default="eu-west-1")
    ap.add_argument("--table-bucket-arn", required=True)
    args = ap.parse_args(argv)
    report = build(s3tables_catalog(args.region, args.table_bucket_arn), args.plants)
    report["gb"] = round(report["bytes"] / 1024**3, 2)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
