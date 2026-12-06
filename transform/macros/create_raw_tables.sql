{#- Athena only: register the raw Parquet folders as external tables in the default Glue catalog.
    dbt run-operation create_raw_tables --target athena -#}
{% macro create_raw_tables() %}
  {% set bucket = env_var('LAKE_BUCKET') %}
  {% set db = 'dbt_iceberg_me_raw' %}
  {% set ddl = [
    "create database if not exists " ~ db,
    "create external table if not exists " ~ db ~ ".power (country string, ts_epoch bigint, production_type string, value double, ingested_at string) stored as parquet location 's3://" ~ bucket ~ "/raw/power/'",
    "create external table if not exists " ~ db ~ ".price (country string, bzn string, ts_epoch bigint, eur_mwh double, licence string, ingested_at string) stored as parquet location 's3://" ~ bucket ~ "/raw/price/'",
    "create external table if not exists " ~ db ~ ".weather (country string, lat double, lon double, ts_epoch bigint, wind_speed_100m double, shortwave_radiation double, temperature_2m double, cloud_cover double, ingested_at string) stored as parquet location 's3://" ~ bucket ~ "/raw/weather/'"
  ] %}
  {% for stmt in ddl %}
    {% do run_query(stmt) %}
    {{ log("ok: " ~ stmt[:80], info=True) }}
  {% endfor %}
{% endmacro %}
