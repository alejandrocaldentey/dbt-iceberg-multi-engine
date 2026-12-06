-- 15-minute MW to hourly average MW. A category can hold several production types
-- (wind = onshore + offshore), so sum per hour and divide by the number of quarter-hours.
with per_hour as (
    select
        country,
        hour_epoch,
        count(distinct ts_epoch) as quarter_hours,
        sum(case when category = 'load' then value end) as load_sum,
        sum(case when category = 'residual_load' then value end) as residual_load_sum,
        sum(case when category = 'wind' then value end) as wind_sum,
        sum(case when category = 'solar' then value end) as solar_sum,
        sum(case when category = 'nuclear' then value end) as nuclear_sum,
        sum(case when category = 'fossil' then value end) as fossil_sum,
        sum(case when category = 'hydro' then value end) as hydro_sum,
        avg(case when category = 'renewable_share_load_pct' then value end) as renewable_share_load_pct
    from {{ ref('stg_power') }}
    group by country, hour_epoch
)
select
    country,
    hour_epoch,
    quarter_hours,
    load_sum / quarter_hours as load_mw,
    residual_load_sum / quarter_hours as residual_load_mw,
    coalesce(wind_sum, 0) / quarter_hours as wind_mw,
    coalesce(solar_sum, 0) / quarter_hours as solar_mw,
    coalesce(nuclear_sum, 0) / quarter_hours as nuclear_mw,
    coalesce(fossil_sum, 0) / quarter_hours as fossil_mw,
    coalesce(hydro_sum, 0) / quarter_hours as hydro_mw,
    renewable_share_load_pct
from per_hour
