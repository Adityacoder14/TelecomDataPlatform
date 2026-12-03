-- Grain: one row per support ticket (latest status).
select
    ticket_id,
    customer_id,
    ticket_date,
    cast(strftime(ticket_date, '%Y%m%d') as integer)    as date_key,
    subject,
    category,
    status,
    priority,
    status in ('Open', 'In Progress')                   as is_open
from {{ ref('stg_oltp__support_tickets') }}
