-- Incremental extracts are at-least-once, so the same recharge can appear twice: keep one.
select
    RechargeID                          as recharge_id,
    SIMID                               as sim_id,
    RechargeDate                        as recharge_date,
    cast(Amount as decimal(12, 2))      as amount,
    PaymentMode                         as payment_mode,
    _extracted_at                       as extracted_at
from {{ source('bronze_oltp', 'recharges') }}
qualify row_number() over (partition by RechargeID order by _extracted_at desc) = 1
