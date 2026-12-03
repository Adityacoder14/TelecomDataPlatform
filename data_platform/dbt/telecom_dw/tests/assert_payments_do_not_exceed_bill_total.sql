-- The app refuses over-payments; the warehouse checks the rule still holds.
select bill_id, total_amount, paid_amount
from {{ ref('fct_bills') }}
where paid_amount > total_amount + 0.01
