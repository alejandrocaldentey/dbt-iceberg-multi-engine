-- Governance (ADR 0004): no price may come from a zone without an open licence.
select country from {{ ref('fct_energy_hourly') }}
where country = 'es' and price_eur_mwh is not null
