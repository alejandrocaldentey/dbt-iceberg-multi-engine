"""Energy-Charts (Fraunhofer ISE) client: public net generation and day-ahead prices.

Docs: https://api.energy-charts.info. Data licence: CC BY 4.0, attribution energy-charts.info,
except day-ahead prices, whose licence is stated per bidding zone in each response.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import requests

BASE_URL = "https://api.energy-charts.info"
OPEN_LICENCE_MARKER = "CC BY 4.0"


@dataclass
class RateLimitedSession:
    """Spaces calls to the same endpoint and honours Retry-After on HTTP 429."""

    min_interval_s: float = 31.0
    max_retries: int = 6
    _last_call: dict[str, float] = field(default_factory=dict)
    _session: requests.Session = field(default_factory=requests.Session)

    def get_json(self, endpoint: str, params: dict) -> dict:
        for attempt in range(self.max_retries):
            wait = self.min_interval_s - (time.monotonic() - self._last_call.get(endpoint, -1e9))
            if wait > 0:
                time.sleep(wait)
            self._last_call[endpoint] = time.monotonic()
            try:
                resp = self._session.get(f"{BASE_URL}/{endpoint}", params=params, timeout=120)
            except (requests.ConnectionError, requests.Timeout):
                # The API sometimes drops connections from shared CI IPs: back off and retry.
                time.sleep(30 * (attempt + 1))
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                time.sleep(float(resp.headers.get("Retry-After", 60)) + 1)
                continue
            if resp.status_code == 404:
                return {}
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"{endpoint} failed after {self.max_retries} attempts")


def parse_public_power(payload: dict, country: str) -> list[dict]:
    """Long format: one row per (timestamp, production type)."""
    rows: list[dict] = []
    stamps = payload.get("unix_seconds") or []
    for series in payload.get("production_types") or []:
        for ts, value in zip(stamps, series.get("data") or [], strict=False):
            if value is None:
                continue
            rows.append(
                {
                    "country": country,
                    "ts_epoch": int(ts),
                    "production_type": series["name"],
                    "value": float(value),
                }
            )
    return rows


def is_open_licence(licence: str | None) -> bool:
    return bool(licence) and OPEN_LICENCE_MARKER in licence


def parse_price(payload: dict, country: str, bzn: str) -> tuple[list[dict], dict]:
    """Returns (rows, licence decision). Rows are empty when the zone is not openly licensed."""
    licence = payload.get("license_info")
    decision = {
        "bzn": bzn,
        "country": country,
        "licence": licence,
        "published": is_open_licence(licence),
    }
    if not decision["published"]:
        return [], decision
    rows = [
        {
            "country": country,
            "bzn": bzn,
            "ts_epoch": int(ts),
            "eur_mwh": float(p),
            "licence": licence,
        }
        for ts, p in zip(
            payload.get("unix_seconds") or [], payload.get("price") or [], strict=False
        )
        if p is not None
    ]
    return rows, decision


def fetch_power(session: RateLimitedSession, country: str, start: str, end: str) -> list[dict]:
    payload = session.get_json("public_power", {"country": country, "start": start, "end": end})
    return parse_public_power(payload, country)


def fetch_price(
    session: RateLimitedSession, country: str, bzn: str, start: str, end: str
) -> tuple[list[dict], dict]:
    payload = session.get_json("price", {"bzn": bzn, "start": start, "end": end})
    return parse_price(payload, country, bzn)
