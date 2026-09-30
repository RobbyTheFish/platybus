{{ config(materialized='view') }}
select
    cast(id as integer)                  as payment_id,
    cast(order_id as integer)            as order_id,
    cast(payment_method as varchar)      as payment_method,
    -- amounts are stored in cents
    cast(amount as double) / 100         as amount
from {{ source('raw', 'payments') }}
