-- config: materialized=table
-- tests: not_null(customer_id), unique(customer_id), accepted_values(country: US|IN|GB|DE|CA)
select customer_id, customer_name, country, signup_at
from {{ ref('stg_customers') }}
