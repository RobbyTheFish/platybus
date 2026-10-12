{#-
  Schema of a model = the first folder under models/ (models/staging/x.sql -> staging.x),
  unless config(schema='...') or +schema says otherwise. The name is used as written:
  dbt's default "<target schema>_<custom schema>" prefix is not applied, so the same
  model file builds the same relation under the dbt and the sql engine.
-#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is not none -%}
        {{ custom_schema_name | trim }}
    {%- elif node.resource_type == 'model' and node.fqn | length > 2 -%}
        {{ node.fqn[1] }}
    {%- else -%}
        {{ target.schema }}
    {%- endif -%}
{%- endmacro %}
