-- How cheap is power when wind and sun cover more of the load? Bands of 10 points of share.
select
    country,
    year,
    cast(floor(least(wind_solar_share, 0.999) * 10) * 10 as integer) as share_band_pct,
    count(*) as hours,
    avg(price_eur_mwh) as avg_price_eur_mwh,
    -- bigint on both engines: DuckDB sums integers into HUGEINT, which Iceberg stores as decimal(38,0)
    cast(sum(case when price_eur_mwh < 0 then 1 else 0 end) as bigint) as negative_price_hours
from {{ ref('fct_energy_hourly') }}
where price_eur_mwh is not null and wind_solar_share is not null
group by 1, 2, 3
