{{ config(materialized='view') }}
select
    cast(id as integer)      as order_id,
    cast(user_id as integer) as customer_id,
    cast(order_date as date) as order_date,
    cast(status as varchar)  as status
from {{ source('raw', 'orders') }}
