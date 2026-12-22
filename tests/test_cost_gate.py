"""Cost gate (ADR 0005) on a local Iceberg table: no cloud, no network."""

from __future__ import annotations

import pyarrow as pa
import pytest

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlglot")

from cost.estimate import NotAllowed, estimate
from cost.gate import decide
from cost.prices import ATHENA_MIN_BYTES, GB, athena_usd


@pytest.fixture(scope="module")
def catalog(tmp_path_factory):
    from pyiceberg.catalog.sql import SqlCatalog
    from pyiceberg.transforms import IdentityTransform

    root = tmp_path_factory.mktemp("wh")
    cat = SqlCatalog("t", uri=f"sqlite:///{root}/cat.db", warehouse=f"file://{root}")
    cat.create_namespace("marts")
    schema = pa.schema(
        [
            ("country", pa.string()),
            ("year", pa.int32()),
            ("hour_of_day_utc", pa.int32()),
            ("price_eur_mwh", pa.float64()),
            ("note", pa.string()),
        ]
    )
    table = cat.create_table("marts.energy", schema=schema)
    with table.update_spec() as upd:
        upd.add_field("country", IdentityTransform(), "country")
    n = 20_000
    for country in ("DE", "ES", "FR"):
        table.append(
            pa.table(
                {
                    "country": [country] * n,
                    "year": [2024 + (i % 3) for i in range(n)],
                    "hour_of_day_utc": [i % 24 for i in range(n)],
                    "price_eur_mwh": [float(i % 300) for i in range(n)],
                    "note": [f"free text that is rather long {i}" for i in range(n)],
                },
                schema=schema,
            )
        )
    return cat


def est(catalog, sql):
    return estimate(sql, catalog, "marts")


def test_reads_only_the_columns_it_uses(catalog):
    one = est(catalog, "select price_eur_mwh from energy")
    star = est(catalog, "select * from energy")
    assert 0 < one.scanned_bytes < star.scanned_bytes / 2
    assert star.tables[0].columns == ["country", "hour_of_day_utc", "note", "price_eur_mwh", "year"]


def test_filter_on_partition_drops_files(catalog):
    all_c = est(catalog, "select avg(price_eur_mwh) from energy")
    es = est(catalog, "select avg(price_eur_mwh) from energy where country = 'ES'")
    assert (all_c.tables[0].files_kept, es.tables[0].files_kept) == (3, 1)
    assert es.scanned_bytes < all_c.scanned_bytes


def test_untranslatable_filter_is_ignored_on_the_safe_side(catalog):
    plain = est(catalog, "select price_eur_mwh from energy")
    odd = est(catalog, "select price_eur_mwh from energy where lower(country) = 'es'")
    assert odd.scanned_bytes >= plain.scanned_bytes - 1  # no pruning claimed


def test_count_star_still_charges_something(catalog):
    e = est(catalog, "select count(*) from energy")
    assert e.scanned_bytes > 0 and e.notes


def test_small_scan_pays_the_athena_minimum(catalog):
    e = est(catalog, "select price_eur_mwh from energy where country = 'ES'")
    assert e.athena_billed_bytes == ATHENA_MIN_BYTES


@pytest.mark.parametrize(
    "sql",
    [
        "drop table energy",
        "insert into energy select * from energy",
        "delete from energy where year = 2024",
        "select 1; select 2",
        "create table x as select * from energy",
    ],
)
def test_refuses_anything_but_one_read(catalog, sql):
    with pytest.raises(NotAllowed):
        est(catalog, sql)


def test_cte_and_alias_resolve_to_the_physical_table(catalog):
    e = est(
        catalog,
        "with x as (select e.price_eur_mwh from energy e where e.year = 2025) select * from x",
    )
    assert [t.table for t in e.tables] == ["marts.energy"]


def test_a_cte_named_like_a_table_does_not_hide_it(catalog):
    plain = est(catalog, "select * from energy")
    for sql in (
        "with energy as (select * from marts.energy) select * from energy",
        "with energy as (select * from energy) select * from energy",
    ):
        assert est(catalog, sql).scanned_bytes == plain.scanned_bytes


@pytest.mark.parametrize(
    "sql",
    [
        "select price_eur_mwh from energy union all select price_eur_mwh from energy",
        "with x as (select price_eur_mwh from energy) select * from x a, x b",
        "select a.price_eur_mwh from energy a join energy b on a.price_eur_mwh = b.price_eur_mwh",
        "select year from energy where year > (select avg(year) from energy)",
    ],
)
def test_every_read_of_a_table_is_charged(catalog, sql):
    e = est(catalog, sql)
    assert any("read 2 times" in note for note in e.notes)


def test_filter_prunes_only_a_simple_one_table_query(catalog):
    for sql in (
        "select a.year from energy a join energy b on a.year = b.year where a.country = 'ES'",
        "select * from (select note as country from energy) x where country = 'ES'",
        "with x as (select year from energy) select * from x where year = 2025",
    ):
        e = est(catalog, sql)
        assert all(s.files_kept == s.files_total for s in e.tables), sql


def test_join_using_and_whole_row_charge_their_columns(catalog):
    using = est(catalog, "select a.note from energy a join energy b using (year)")
    assert "year" in using.tables[0].columns
    row = est(catalog, "select energy from energy")
    assert len(row.tables[0].columns) == 5


def test_refuses_a_table_in_another_catalog(catalog):
    with pytest.raises(NotAllowed):
        est(catalog, "select * from awsdatacatalog.marts.energy")


def test_gate_runs_small_asks_big_refuses_over_budget(catalog):
    small = est(catalog, "select price_eur_mwh from energy")
    assert decide(small, spent_this_month_usd=0).action == "run"
    big = type(small)(
        **{
            **small.__dict__,
            "scanned_bytes": 5 * GB,
            "athena_billed_bytes": 5 * GB,
            "athena_usd": athena_usd(5 * GB),
            "duckdb_remote_usd": 0.45,
        }
    )
    d = decide(big, spent_this_month_usd=0)
    assert (d.action, d.engine) == ("ask_person", "athena")
    assert decide(big, spent_this_month_usd=0.99).action == "refuse"


def test_tiny_scan_is_cheaper_on_duckdb_big_scan_on_athena():
    from cost.prices import MB, duckdb_remote_usd

    assert duckdb_remote_usd(100_000) < athena_usd(100_000)  # Athena bills 10 MB anyway
    assert duckdb_remote_usd(500 * MB) > athena_usd(500 * MB)  # egress is 18x the scan price


def test_ledger_counts_billed_dml_only():
    from datetime import UTC, datetime

    from cost.ledger import month_start, spent_usd
    from cost.prices import MB

    qs = [
        {"statement_type": "DML", "scanned_bytes": 1 * MB},  # billed 10 MB
        {"statement_type": "DML", "scanned_bytes": 25 * MB + 1},  # billed 26 MB
        {"statement_type": "DDL", "scanned_bytes": 0},
        {"statement_type": "DML", "scanned_bytes": 0},  # nothing scanned, nothing billed
        {"statement_type": "DML", "scanned_bytes": 50 * MB, "state": "FAILED"},  # free
        {"statement_type": "DML", "scanned_bytes": 4 * MB, "state": "CANCELLED"},  # billed 10 MB
    ]
    assert spent_usd(qs) == pytest.approx(46 * MB / 1024**4 * 5)
    assert month_start(datetime(2026, 12, 18, 16, 5, tzinfo=UTC)) == datetime(
        2026, 12, 1, tzinfo=UTC
    )


def _hours(n=48):
    import numpy as np

    return pa.table(
        {
            "country": ["DE"] * (n // 2) + ["ES"] * (n - n // 2),
            "hour_epoch": pa.array(np.arange(n, dtype="int64") * 3600),
            "year": pa.array(np.full(n, 2025, dtype="int32")),
            "month": pa.array(np.full(n, 1, dtype="int32")),
            "hour_of_day_utc": pa.array((np.arange(n) % 24).astype("int32")),
            "load_mw": pa.array(np.linspace(20000, 40000, n)),
            "wind_solar_share": pa.array(np.linspace(0, 1, n)),
            "price_eur_mwh": pa.array(np.linspace(-5, 150, n)),
        }
    )


def test_synthetic_plants_are_labelled_and_reproducible():
    from cost.synthetic import plants_for

    a, b = plants_for(_hours(), 0, 3), plants_for(_hours(), 0, 3)
    assert a.num_rows == 3 * 48 and a.equals(b)
    assert all(a["is_synthetic"].to_pylist())
    assert sorted(set(a["plant_id"].to_pylist())) == [0, 1, 2]


def test_synthetic_build_partitions_by_country(tmp_path):
    from pyiceberg.catalog.sql import SqlCatalog

    from cost.synthetic import build

    cat = SqlCatalog("s", uri=f"sqlite:///{tmp_path}/c.db", warehouse=f"file://{tmp_path}")
    cat.create_namespace("athena_marts")
    src = cat.create_table("athena_marts.fct_energy_hourly", schema=_hours().schema)
    src.append(_hours())
    report = build(cat, plants=5, batch=2)
    assert report["rows"] == 5 * 48
    table = cat.load_table("synthetic.plant_energy_hourly")
    assert "SYNTHETIC" in table.properties["comment"]
    es = estimate(
        "select sum(energy_cost_eur) from plant_energy_hourly where country = 'ES'",
        cat,
        "synthetic",
    )
    assert es.tables[0].files_kept < es.tables[0].files_total


def test_measure_runs_only_what_the_gate_allows(catalog):
    from cost.measure import measure

    probes = [
        {"id": "a", "what": "small", "sql": "select price_eur_mwh from energy"},
        {"id": "b", "what": "write", "sql": "select * from energy"},
    ]
    calls = []

    def runner(sql):
        calls.append(sql)
        return {"query_id": "q", "state": "SUCCEEDED", "error": "", "scanned_bytes": 1000}

    rows = measure(probes, catalog, "marts", spent_usd=1.0, runner=runner)
    # the monthly USD 1 is spent: even the 10 MB minimum would pass the budget, so nothing runs
    assert calls == [] and {r["gate"] for r in rows} == {"refuse"}
    rows = measure(probes, catalog, "marts", spent_usd=0, runner=runner)
    assert len(calls) == 2 and rows[0]["ran"] and rows[0]["same_billing"]
