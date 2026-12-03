{#- Use the schema names as written (staging, core, analytics) instead of dbt's
    default "<target>_<schema>", so Power BI and analysts see clean names. -#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name | trim if custom_schema_name else target.schema }}
{%- endmacro %}
