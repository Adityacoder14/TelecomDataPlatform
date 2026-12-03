select
    PaymentID                           as payment_id,
    BillID                              as bill_id,
    PaymentDate                         as payment_date,
    cast(Amount as decimal(12, 2))      as amount,
    PaymentMode                         as payment_mode,
    _extracted_at                       as extracted_at
from {{ source('bronze_oltp', 'payments') }}
qualify row_number() over (partition by PaymentID order by _extracted_at desc) = 1
