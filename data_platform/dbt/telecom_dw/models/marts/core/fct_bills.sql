-- Grain: one row per postpaid bill, with what has been paid so far.
with paid as (
    select
        bill_id,
        sum(amount)         as paid_amount,
        count(*)            as payments,
        max(payment_date)   as last_payment_date
    from {{ ref('stg_oltp__payments') }}
    group by bill_id
)

select
    b.bill_id,
    b.customer_id,
    b.sim_id,
    s.sim_key,
    s.plan_id,
    b.bill_date,
    cast(strftime(b.bill_date, '%Y%m%d') as integer)            as date_key,
    b.due_date,
    b.base_amount,
    b.gst_amount,
    b.total_amount,
    coalesce(p.paid_amount, 0)                                  as paid_amount,
    greatest(b.total_amount - coalesce(p.paid_amount, 0), 0)    as balance,
    b.status,
    coalesce(p.payments, 0)                                     as payments,
    case when b.status = 'Paid' then date_diff('day', b.bill_date, p.last_payment_date) end as days_to_pay,
    b.status = 'Paid' and p.last_payment_date <= b.due_date     as paid_on_time
from {{ ref('stg_oltp__bills') }} b
left join paid p using (bill_id)
left join {{ ref('int_sim_cards__scd2') }} s
    on s.sim_id = b.sim_id
   and b.bill_date between s.valid_from and s.valid_to
