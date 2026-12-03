{#- Fails for every row where the SQL expression is not true, e.g. "amount > 0". -#}
{% test expression_is_true(model, expression, column_name=None) %}
select * from {{ model }} where not ({{ expression }})
{% endtest %}
