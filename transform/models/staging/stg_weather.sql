with ranked as (
    select
        *,
        row_number() over (partition by country, ts_epoch order by ingested_at desc) as rn
    from {{ source('raw', 'weather') }}
)
select
    country,
    ts_epoch - (ts_epoch % 3600) as hour_epoch,
    wind_speed_100m,
    shortwave_radiation,
    temperature_2m,
    cloud_cover
from ranked
where rn = 1
