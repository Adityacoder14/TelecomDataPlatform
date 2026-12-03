{#- The latest day with network data. Marts are calculated "as of" this day,
    so results are reproducible (they do not change with the wall clock). -#}
{% macro as_of_date() -%}
    (select max(usage_date) from {{ ref('fct_usage_daily') }})
{%- endmacro %}
