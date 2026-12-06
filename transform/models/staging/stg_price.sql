with ranked as (
    select
        country,
        bzn,
        ts_epoch,
        eur_mwh,
        row_number() over (partition by bzn, ts_epoch order by ingested_at desc) as rn
    from {{ source('raw', 'price') }}
    where licence like '%CC BY 4.0%'  -- second line of defence after ingestion (ADR 0004)
)
select country, bzn, ts_epoch, ts_epoch - (ts_epoch % 3600) as hour_epoch, eur_mwh
from ranked
where rn = 1
