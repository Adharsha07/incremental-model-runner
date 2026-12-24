-- config: materialized=incremental, unique_key=order_id, watermark=updated_at, lookback=6 hours
-- tests: not_null(order_id), unique(order_id), accepted_values(status: placed|shipped|returned), relationships(customer_id -> dim_customers.customer_id)
select
    order_id,
    customer_id,
    status,
    amount,
    updated_at
from {{ ref('stg_orders') }}
{% if is_incremental() %}
-- Only rows newer than what is already loaded (minus the lookback window).
where updated_at > {{ watermark }}
{% endif %}
