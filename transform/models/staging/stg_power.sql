-- Latest ingested value per key: raw is append-only and runs overlap (rolling window).
with ranked as (
    select
        country,
        ts_epoch,
        production_type,
        value,
        row_number() over (
            partition by country, ts_epoch, production_type order by ingested_at desc
        ) as rn
    from {{ source('raw', 'power') }}
)
select
    country,
    ts_epoch,
    ts_epoch - (ts_epoch % 3600) as hour_epoch,
    production_type,
    case
        when production_type = 'Load' then 'load'
        when production_type = 'Residual load' then 'residual_load'
        when production_type in ('Wind onshore', 'Wind offshore') then 'wind'
        when production_type = 'Solar' then 'solar'
        when production_type = 'Nuclear' then 'nuclear'
        when production_type like 'Fossil%' then 'fossil'
        when production_type in ('Hydro Run-of-River', 'Hydro water reservoir') then 'hydro'
        when production_type in ('Biomass', 'Geothermal') then 'other_renewable'
        when production_type = 'Renewable share of load' then 'renewable_share_load_pct'
        else 'other'
    end as category,
    value
from ranked
where rn = 1
