-- For a plant that can shift load: average price by month and hour of day (UTC).
-- No materialised rank: a rank over float averages flips on near-ties between engines and runs
-- (engine-differences #9). Consumers sort by avg_price_eur_mwh at read time.
select
    country,
    month,
    hour_of_day_utc,
    count(*) as hours,
    avg(price_eur_mwh) as avg_price_eur_mwh
from {{ ref('fct_energy_hourly') }}
where price_eur_mwh is not null
group by 1, 2, 3
