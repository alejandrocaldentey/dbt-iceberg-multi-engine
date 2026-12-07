import pytest

from ingestion import energy_charts as ec

POWER = {
    "unix_seconds": [1735686000, 1735686900],
    "production_types": [
        {"name": "Load", "data": [50000.0, None]},
        {"name": "Solar", "data": [0.0, 1.5]},
    ],
}


def test_parse_public_power_is_long_and_skips_nulls():
    rows = ec.parse_public_power(POWER, "de")
    assert len(rows) == 3
    assert {r["production_type"] for r in rows} == {"Load", "Solar"}
    assert all(r["country"] == "de" for r in rows)


def test_open_licence_prices_are_kept():
    payload = {
        "license_info": "CC BY 4.0 (creativecommons.org/licenses/by/4.0) from Bundesnetzagentur",
        "unix_seconds": [1, 2],
        "price": [10.0, None],
    }
    rows, decision = ec.parse_price(payload, "de", "DE-LU")
    assert decision["published"] is True
    assert [r["eur_mwh"] for r in rows] == [10.0]


@pytest.mark.parametrize(
    "licence", ["The data provided herein is for private and internal use only.", None, ""]
)
def test_closed_licence_prices_are_dropped(licence):
    rows, decision = ec.parse_price(
        {"license_info": licence, "unix_seconds": [1], "price": [5.0]}, "es", "ES"
    )
    assert rows == []
    assert decision["published"] is False


@pytest.mark.live
def test_live_public_power_and_licence():
    session = ec.RateLimitedSession(min_interval_s=0)
    assert ec.fetch_power(session, "de", "2025-01-01", "2025-01-01")
    _, decision = ec.fetch_price(session, "es", "ES", "2025-01-01", "2025-01-01")
    assert decision["published"] is False


def test_session_retries_dropped_connections(monkeypatch):
    calls = {"n": 0}

    class Resp:
        status_code = 200
        headers: dict = {}  # noqa: RUF012

        def raise_for_status(self):
            pass

        def json(self):
            return {"ok": True}

    def flaky_get(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ec.requests.ConnectionError("dropped")
        return Resp()

    monkeypatch.setattr(ec.time, "sleep", lambda s: None)
    session = ec.RateLimitedSession(min_interval_s=0)
    monkeypatch.setattr(session._session, "get", flaky_get)
    assert session.get_json("price", {}) == {"ok": True}
    assert calls["n"] == 2
