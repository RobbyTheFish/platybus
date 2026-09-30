{{ config(materialized='table') }}
-- One row per day with at least one order. Revenue excludes returned orders
-- (statuses in var('excluded_statuses')).
{% set excluded = var('excluded_statuses', ['returned']) %}
select
    order_date                                   as day,
    cast(count(*) as bigint)                     as orders,
    cast(round(coalesce(sum(amount) filter (
        where status not in ({% for s in excluded %}'{{ s }}'{{ ", " if not loop.last }}{% endfor %})
    ), 0), 2) as double)                         as revenue
from {{ ref('marts.orders') }}
group by order_date
order by day
