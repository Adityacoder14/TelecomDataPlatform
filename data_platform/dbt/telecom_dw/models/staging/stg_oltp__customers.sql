-- Latest snapshot of each customer. Personal data is masked here (silver layer):
-- the warehouse keeps the email domain and a hash, and only the last 4 phone digits.
with snapshots as (
    select * from {{ source('bronze_oltp', 'customers') }}
),

latest as (
    select * from snapshots
    where snapshot_date = (select max(snapshot_date) from snapshots)
)

select
    CustomerID                                   as customer_id,
    trim(FirstName) || ' ' || trim(LastName)     as customer_name,
    'XXXXXX' || right(Phone, 4)                  as phone_masked,
    lower(split_part(Email, '@', 2))             as email_domain,
    sha256(lower(trim(Email)))                   as email_hash,
    trim(City)                                   as city,
    RegistrationDate                             as registration_date,
    snapshot_date                                as as_of_date
from latest
