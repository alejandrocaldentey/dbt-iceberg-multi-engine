-- For a plant that can shift load: average price by month and hour of day (UTC).
select
    country,
    month,
    hour_of_day_utc,
    count(*) as hours,
    avg(price_eur_mwh) as avg_price_eur_mwh,
    rank() over (partition by country, month order by avg(price_eur_mwh)) as price_rank_in_day
from {{ ref('fct_energy_hourly') }}
where price_eur_mwh is not null
group by 1, 2, 3
