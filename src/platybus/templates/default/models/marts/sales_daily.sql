{{ config(materialized='table') }}
select cast(date_trunc('day', created_at) as date) as day,
       count(*)                                    as orders,
       sum(amount)                                 as revenue
from {{ ref('stg_orders') }}
group by 1
order by 1
