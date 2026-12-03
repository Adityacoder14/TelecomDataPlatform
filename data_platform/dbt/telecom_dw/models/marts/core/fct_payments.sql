-- Grain: one row per payment against a bill.
select
    p.payment_id,
    p.bill_id,
    b.customer_id,
    b.sim_id,
    p.payment_date,
    cast(strftime(p.payment_date, '%Y%m%d') as integer)     as date_key,
    p.amount,
    p.payment_mode,
    p.payment_date > b.due_date                             as paid_after_due_date
from {{ ref('stg_oltp__payments') }} p
join {{ ref('stg_oltp__bills') }} b using (bill_id)
