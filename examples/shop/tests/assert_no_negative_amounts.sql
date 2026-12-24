-- Singular test: returns the rows that break the rule. Zero rows = pass.
select * from {{ ref('fct_orders') }} where amount < 0
