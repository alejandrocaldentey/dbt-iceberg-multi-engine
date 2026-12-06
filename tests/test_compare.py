from compare.engines import MB, athena_cost, billed_bytes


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
