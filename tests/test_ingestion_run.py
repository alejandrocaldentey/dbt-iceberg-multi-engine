from datetime import date

from ingestion import open_meteo
from ingestion.run import chunks


def test_chunks_split_on_calendar_years():
    assert chunks(date(2024, 11, 1), date(2025, 2, 1)) == [
        ("2024-11-01", "2024-12-31"),
        ("2025-01-01", "2025-02-01"),
    ]


def test_parse_weather_one_row_per_country_and_hour():
    locs = [{"hourly": {"time": [0, 3600], "wind_speed_100m": [5.0, None]}}]
    rows = open_meteo.parse_weather(locs, ["de"], {"de": (51.2, 10.4)}, ["wind_speed_100m"])
    assert [r["wind_speed_100m"] for r in rows] == [5.0, None]
    assert rows[0]["country"] == "de"
