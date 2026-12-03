-- Latest state of each bill. GST and total are computed by SQL Server and copied as-is.
with snapshots as (
    select * from {{ source('bronze_oltp', 'bills') }}
)

select
    BillID                                  as bill_id,
    CustomerID                              as customer_id,
    SIMID                                   as sim_id,
    BillDate                                as bill_date,
    DueDate                                 as due_date,
    cast(BaseAmount as decimal(12, 2))      as base_amount,
    cast(GSTAmount as decimal(12, 2))       as gst_amount,
    cast(TotalAmount as decimal(12, 2))     as total_amount,
    Status                                  as status,
    snapshot_date                           as as_of_date
from snapshots
where snapshot_date = (select max(snapshot_date) from snapshots)
