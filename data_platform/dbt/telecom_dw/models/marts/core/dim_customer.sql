-- Current customer attributes (SCD Type 1) plus status derived from their SIM history.
with current_sims as (
    select * from {{ ref('int_sim_cards__scd2') }} where is_current
),

status as (
    select
        customer_id,
        count(*)                                        as sims_total,
        count(*) filter (where status = 'Active')       as sims_active,
        count(*) filter (where status = 'Suspended')    as sims_suspended,
        case
            when count(*) filter (where status = 'Active') > 0    then 'Active'
            when count(*) filter (where status = 'Suspended') > 0 then 'Suspended'
            else 'Churned'
        end                                             as customer_status,
        -- When the last SIM went inactive (only meaningful for churned customers)
        max(valid_from) filter (where status = 'Inactive') as last_deactivation_date
    from current_sims
    group by customer_id
)

select
    c.customer_id,
    c.customer_name,
    c.phone_masked,
    c.email_domain,
    c.email_hash,
    c.city,
    c.registration_date,
    date_diff('day', c.registration_date, c.as_of_date)        as tenure_days,
    coalesce(s.customer_status, 'No SIM')                      as customer_status,
    case when s.customer_status = 'Churned' then s.last_deactivation_date end as churn_date,
    coalesce(s.sims_total, 0)                                  as sims_total,
    coalesce(s.sims_active, 0)                                 as sims_active,
    coalesce(s.sims_suspended, 0)                              as sims_suspended
from {{ ref('stg_oltp__customers') }} c
left join status s using (customer_id)
