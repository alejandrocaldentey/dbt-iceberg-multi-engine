-- Merit-order effect: change in day-ahead price per +1 point of wind+solar share of load.
select
    country,
    year,
    count(*) as hours,
    regr_slope(price_eur_mwh, wind_solar_share * 100) as eur_mwh_per_share_point,
    corr(price_eur_mwh, wind_solar_share) as correlation,
    round(avg(price_eur_mwh), 4) as avg_price_eur_mwh
from {{ ref('fct_energy_hourly') }}
where price_eur_mwh is not null and wind_solar_share is not null
group by 1, 2
having count(*) >= 24 * 7
