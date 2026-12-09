# ADR 0004 — Licence-aware ingestion: only openly licensed prices are published

- **Status:** Accepted — signed by Alejandro Caldentey on 2026-12-09.
- **Deciders:** Alejandro Caldentey
- **Date:** 2026-12-06

## Context

Energy-Charts states the licence of day-ahead prices per bidding zone in every response. Several
zones are CC BY 4.0 (from Bundesnetzagentur / SMARD.de); others, such as Spain, are "for private and
internal use only". This repository is public, so a closed-licence price would be redistributed.

## Decision

The licence is treated as a data contract:

1. Ingestion drops price rows whose licence is not CC BY 4.0 and writes the decision per zone to the
   run report.
2. Staging filters again on the stored licence (second line of defence).
3. A dbt test fails the build if any Spanish price reaches the marts.

Generation and load data (CC BY 4.0, energy-charts.info) is kept for every country, so Spain still
appears in the mix analysis, without prices.

## Consequences

- ✅ Governance enforced in code, visible in CI, not a paragraph in a README.
- ⚠️ The price analysis covers DE-LU, FR, NL, PL and AT, not Spain. Stated in the dashboard.
