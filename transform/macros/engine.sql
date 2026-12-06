{#- Everything engine-specific lives in this file. Each dispatch here is a line in the
    "what breaks when you swap the engine" log (docs/engine-differences.md). -#}

{% macro epoch_to_ts(col) %}{{ return(adapter.dispatch('epoch_to_ts')(col)) }}{% endmacro %}
{% macro default__epoch_to_ts(col) %}to_timestamp({{ col }}){% endmacro %}
{#- DuckDB: make_timestamp(micros) gives a naive UTC timestamp, not a TIMESTAMPTZ. -#}
{% macro duckdb__epoch_to_ts(col) %}make_timestamp(cast({{ col }} as bigint) * 1000000){% endmacro %}
{#- Athena: Iceberg needs timestamp(6) without time zone; from_unixtime returns a zoned value. -#}
{% macro athena__epoch_to_ts(col) %}cast(from_unixtime({{ col }}) as timestamp(6)){% endmacro %}

{% macro string_type() %}{{ return(adapter.dispatch('string_type')()) }}{% endmacro %}
{% macro default__string_type() %}varchar{% endmacro %}
