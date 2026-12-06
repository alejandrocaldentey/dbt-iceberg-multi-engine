{#- <engine>_<layer>, e.g. athena_marts or duckdb_marts: each engine writes its own namespace
    so the two outputs can be compared table by table. -#}
{% macro generate_schema_name(custom_schema_name, node) -%}
  {%- if custom_schema_name is none -%}{{ target.schema }}
  {%- else -%}{{ target.schema }}_{{ custom_schema_name | trim }}{%- endif -%}
{%- endmacro %}
