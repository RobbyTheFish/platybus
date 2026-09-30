-- Used by dashboards/customers.yml (sql_file). Filters are available as :name parameters.
select customer_id,
       first_name || ' ' || last_name as customer,
       first_order,
       most_recent_order,
       number_of_orders,
       round(lifetime_value, 2) as lifetime_value
from marts.customers
where first_order between :first_order_from and :first_order_to
  and number_of_orders >= :min_orders
order by lifetime_value desc nulls last
limit 100
