-- config: materialized=table
-- tests: not_null(customer_id), unique(customer_id)
select
    c.customer_id,
    c.country,
    count(*) as orders,
    sum(case when o.status <> 'returned' then o.amount else 0 end) as net_revenue
from {{ ref('fct_orders') }} as o
join {{ ref('dim_customers') }} as c using (customer_id)
group by c.customer_id, c.country
