{{ config(materialized='table') }}
with customer_orders as (
    select
        customer_id,
        min(order_date)          as first_order,
        max(order_date)          as most_recent_order,
        count(*)                 as number_of_orders,
        sum(amount)              as lifetime_value
    from {{ ref('marts.orders') }}
    group by customer_id
)
select
    c.customer_id,
    c.first_name,
    c.last_name,
    co.first_order,
    co.most_recent_order,
    cast(coalesce(co.number_of_orders, 0) as bigint)  as number_of_orders,
    cast(round(coalesce(co.lifetime_value, 0), 2) as double) as lifetime_value
from {{ ref('stg_customers') }} c
left join customer_orders co using (customer_id)
order by c.customer_id
