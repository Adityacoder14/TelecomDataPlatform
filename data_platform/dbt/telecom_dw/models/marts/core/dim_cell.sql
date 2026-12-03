select
    cell_id,
    city,
    area,
    technology,
    latitude,
    longitude,
    commissioned_date
from {{ ref('cell_towers') }}
