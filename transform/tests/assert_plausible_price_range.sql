-- Day-ahead prices outside the EU harmonised limits (-500 / +4000 EUR/MWh) mean a parsing error.
select * from {{ ref('fct_energy_hourly') }}
where price_eur_mwh < -500 or price_eur_mwh > 4000
