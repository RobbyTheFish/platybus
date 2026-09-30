{{ config(materialized='table', tags=['finance']) }}
{% set methods = ['credit_card', 'coupon', 'bank_transfer', 'gift_card'] %}
with payments as (
    select
        order_id,
        {% for m in methods -%}
        sum(case when payment_method = '{{ m }}' then amount else 0 end) as {{ m }}_amount,
        {% endfor -%}
        sum(amount) as total_amount
    from {{ ref('stg_payments') }}
    group by order_id
)
select
    o.order_id,
    o.customer_id,
    o.order_date,
    o.status,
    cast(coalesce(p.total_amount, 0) as double)         as amount,
    {% for m in methods -%}
    cast(coalesce(p.{{ m }}_amount, 0) as double)       as {{ m }}_amount{{ "," if not loop.last }}
    {% endfor %}
from {{ ref('stg_orders') }} o
left join payments p using (order_id)
order by o.order_id
