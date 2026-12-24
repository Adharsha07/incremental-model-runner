-- config: materialized=view
-- The raw table is an append-only change log: every status change adds a
-- new row. Keep only the latest version of each order.
select
    order_id,
    customer_id,
    lower(status) as status,
    amount_cents / 100.0 as amount,
    updated_at
from {{ source('raw', 'orders') }}
qualify row_number() over (partition by order_id order by updated_at desc) = 1
