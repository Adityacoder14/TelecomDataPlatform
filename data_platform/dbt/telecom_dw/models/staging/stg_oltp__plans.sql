with snapshots as (
    select * from {{ source('bronze_oltp', 'plans') }}
)

select
    PlanID                       as plan_id,
    PlanName                     as plan_name,
    PlanType                     as plan_type,
    cast(MonthlyPrice as decimal(10, 2))  as monthly_price,
    DataAllowanceGB              as data_allowance_gb,
    VoiceMinutes                 as voice_minutes,
    SMSCount                     as sms_count,
    snapshot_date                as as_of_date
from snapshots
where snapshot_date = (select max(snapshot_date) from snapshots)
