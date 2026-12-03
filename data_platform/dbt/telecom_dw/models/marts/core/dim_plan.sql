select
    plan_id,
    plan_name,
    plan_type,
    monthly_price,
    data_allowance_gb,
    voice_minutes,
    sms_count,
    round(monthly_price / nullif(data_allowance_gb, 0), 2) as price_per_gb
from {{ ref('stg_oltp__plans') }}
