{{ config(materialized='view') }}
select id,
       customer,
       cast(created_at as timestamp)   as created_at,
       cast(amount as decimal(12, 2))  as amount,
       status
from {{ source('raw', 'orders') }}
where status <> 'returned'
