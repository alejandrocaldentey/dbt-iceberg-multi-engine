-- For a plant that can shift load: average price by month and hour of day (UTC).
select
    country,
    month,
    hour_of_day_utc,
    count(*) as hours,
    round(avg(price_eur_mwh), 4) as avg_price_eur_mwh,
    -- Rank on the rounded value: near-ties in float averages ranked differently run to run.
    rank() over (partition by country, month order by round(avg(price_eur_mwh), 4)) as price_rank_in_day
from {{ ref('fct_energy_hourly') }}
where price_eur_mwh is not null
group by 1, 2, 3
