-- One row per country and hour: load, generation mix, day-ahead price and weather.
with power as (select * from {{ ref('int_power_hourly') }}),
price as (
    -- Rounded to the business precision: the engines sum floats in a different order, and a
    -- -0.0000000000001 average must not count as a negative-price hour (engine-differences #9).
    select country, hour_epoch, round(avg(eur_mwh), 4) as price_eur_mwh, count(*) as price_points
    from {{ ref('stg_price') }}
    group by country, hour_epoch
),
weather as (select * from {{ ref('stg_weather') }})
select
    power.country || '-' || cast(power.hour_epoch as {{ string_type() }}) as energy_hour_id,
    power.country,
    power.hour_epoch,
    {{ epoch_to_ts('power.hour_epoch') }} as hour_utc,
    year({{ epoch_to_ts('power.hour_epoch') }}) as year,
    month({{ epoch_to_ts('power.hour_epoch') }}) as month,
    hour({{ epoch_to_ts('power.hour_epoch') }}) as hour_of_day_utc,
    power.load_mw,
    power.residual_load_mw,
    power.wind_mw,
    power.solar_mw,
    power.nuclear_mw,
    power.fossil_mw,
    power.hydro_mw,
    case when power.load_mw > 0 then round((power.wind_mw + power.solar_mw) / power.load_mw, 6) end
        as wind_solar_share,
    power.renewable_share_load_pct,
    price.price_eur_mwh,
    weather.wind_speed_100m,
    weather.shortwave_radiation,
    weather.temperature_2m,
    weather.cloud_cover
from power
left join price on price.country = power.country and price.hour_epoch = power.hour_epoch
left join weather on weather.country = power.country and weather.hour_epoch = power.hour_epoch
where power.quarter_hours >= 3   -- drop hours with gaps instead of averaging partial data
