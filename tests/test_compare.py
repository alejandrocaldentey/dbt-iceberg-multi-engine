import duckdb

from compare.engines import KEYS, MARTS, MB, athena_cost, billed_bytes, compare_tables


def test_small_dml_queries_are_billed_10_mb():
    assert billed_bytes(1, "DML") == 10 * MB
    assert billed_bytes(int(10.2 * MB), "DML") == 11 * MB


def test_ddl_is_free():
    assert billed_bytes(5 * MB, "DDL") == 0


def test_athena_cost_reports_share_of_minimum():
    cost = athena_cost(
        [
            {"state": "SUCCEEDED", "statement_type": "DML", "scanned_bytes": MB, "engine_ms": 500},
            {"state": "SUCCEEDED", "statement_type": "DDL", "scanned_bytes": 0, "engine_ms": 100},
            {"state": "FAILED", "statement_type": "DML", "scanned_bytes": 0, "engine_ms": 0},
        ]
    )
    assert cost["billed_mb"] == 10
    assert cost["share_of_bill_from_10mb_minimum"] == 0.9


def _two_schemas():
    con = duckdb.connect()
    for schema in ("a", "b"):
        con.execute(f"create schema {schema}")
        for table, keys in KEYS.items():
            key_cols = ", ".join(f"'k' as {k}" for k in keys)
            con.execute(
                f"create table {schema}.{table} as select {key_cols}, 1.0::double as v, 5 as n"
            )
    return con


def test_float_noise_is_tolerated():
    con = _two_schemas()
    con.execute(f"update b.{MARTS[0]} set v = 1.0 + 1e-13")
    assert all(r["identical"] for r in compare_tables(con, "a", "b").values())


def test_real_differences_are_flagged():
    con = _two_schemas()
    con.execute(f"update b.{MARTS[0]} set v = 1.001")
    con.execute(f"update b.{MARTS[1]} set n = 6")
    report = compare_tables(con, "a", "b")
    assert report[MARTS[0]]["rows_with_different_values"] == 1
    assert report[MARTS[1]]["identical"] is False
    assert report[MARTS[2]]["identical"] is True


def test_two_writers_checksums_ignore_keys_and_compare_floats_with_tolerance():
    from compare.two_writers import compare_stats, numeric_columns, stats_sql

    con = duckdb.connect()
    con.execute("create schema duckdb_marts")
    con.execute(
        "create table duckdb_marts.mart_merit_order as select 'DE' as country, 2025 as year, "
        "1.5::double as avg_price, 10::bigint as hours, 'x' as label"
    )
    table = "duckdb_marts.mart_merit_order"
    cols = numeric_columns(con, table)
    assert cols == ["avg_price", "hours"]  # key 'year' and text column excluded
    row = con.execute(stats_sql(table, cols)).fetchone()
    source = dict(zip(["n", "sum_avg_price", "sum_hours"], row))
    assert compare_stats(source, {**source, "sum_avg_price": 1.5 + 1e-12})["identical"]
    assert not compare_stats(source, {**source, "n": 2})["identical"]
    assert "sum_hours" in compare_stats(source, {**source, "sum_hours": 11.0})["differences"]
