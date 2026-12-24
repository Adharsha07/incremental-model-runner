-- config: materialized=view
-- tests: not_null(customer_id), unique(customer_id)
select
    customer_id,
    trim(name) as customer_name,
    upper(country) as country,
    signup_at
from {{ source('raw', 'customers') }}
