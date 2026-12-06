"""Open-Meteo historical weather (ERA5-based archive). Free for non-commercial use, no key.

Docs: https://open-meteo.com/en/docs/historical-weather-api
"""

from __future__ import annotations

import time

import requests

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"


def fetch_weather(
    points: dict[str, tuple[float, float]], variables: list[str], start: str, end: str
) -> list[dict]:
    """One request for all points; returns one row per (country, hour)."""
    codes = list(points)
    params = {
        "latitude": ",".join(str(points[c][0]) for c in codes),
        "longitude": ",".join(str(points[c][1]) for c in codes),
        "start_date": start,
        "end_date": end,
        "hourly": ",".join(variables),
        "timezone": "GMT",
        "timeformat": "unixtime",
    }
    for attempt in range(5):
        resp = requests.get(ARCHIVE_URL, params=params, timeout=120)
        if resp.status_code == 429:
            time.sleep(30 * (attempt + 1))
            continue
        resp.raise_for_status()
        break
    else:
        raise RuntimeError("Open-Meteo still rate limited after 5 attempts")
    payload = resp.json()
    locations = payload if isinstance(payload, list) else [payload]
    return parse_weather(locations, codes, points, variables)


def parse_weather(
    locations: list[dict], codes: list[str], points: dict, variables: list[str]
) -> list[dict]:
    rows: list[dict] = []
    for code, loc in zip(codes, locations, strict=True):
        hourly = loc["hourly"]
        for i, ts in enumerate(hourly["time"]):
            row = {
                "country": code,
                "lat": points[code][0],
                "lon": points[code][1],
                "ts_epoch": int(ts),
            }
            for var in variables:
                value = hourly.get(var, [None] * len(hourly["time"]))[i]
                row[var] = None if value is None else float(value)
            rows.append(row)
    return rows
