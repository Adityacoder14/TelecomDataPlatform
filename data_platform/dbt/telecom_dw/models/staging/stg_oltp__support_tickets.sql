with snapshots as (
    select * from {{ source('bronze_oltp', 'support_tickets') }}
)

select
    TicketID       as ticket_id,
    CustomerID     as customer_id,
    trim(Subject)  as subject,
    Description    as description,
    TicketDate     as ticket_date,
    Status         as status,
    Priority       as priority,
    -- Simple keyword rules (the app's ML classifier is not used here, so results are reproducible in SQL)
    case
        when regexp_matches(lower(Subject || ' ' || coalesce(Description, '')), 'signal|drop|slow|network|internet') then 'Network'
        when regexp_matches(lower(Subject || ' ' || coalesce(Description, '')), 'bill|charged|amount')              then 'Billing'
        when regexp_matches(lower(Subject || ' ' || coalesce(Description, '')), 'recharge|credited')                then 'Recharge'
        when regexp_matches(lower(Subject || ' ' || coalesce(Description, '')), 'sim|block|lost|stolen')            then 'SIM & Activation'
        when regexp_matches(lower(Subject || ' ' || coalesce(Description, '')), 'plan')                             then 'Plan Change'
        else 'Other'
    end            as category,
    snapshot_date  as as_of_date
from snapshots
where snapshot_date = (select max(snapshot_date) from snapshots)
