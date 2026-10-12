"""Manifest → models, ordering, selection and check-SQL rendering (no dbt process)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from dbt_testkit import load_dbt_project, model_node, sample_manifest

from platybus.errors import ConfigError, NotFoundError
from platybus.scaffold import create_project
from platybus_dbt.engine import DbtContext, DbtTransformProject
from platybus_dbt.manifest import Manifest, parse_manifest


@pytest.fixture
def manifest() -> Manifest:
    return parse_manifest(sample_manifest(), lake="lake")


def ids(models: list[Any]) -> list[str]:
    return [m.id for m in models]


def test_models_are_mapped_in_topological_order(manifest: Manifest) -> None:
    infos = manifest.infos()
    assert [m.id for m in infos] == [
        "staging.stg_customers",
        "staging.stg_orders",
        "marts.orders",
        "marts.customers",
    ]
    orders = infos[2]
    assert (orders.name, orders.schema, orders.materialized) == ("orders", "marts", "incremental")
    assert orders.depends_on == ("staging.stg_orders",)
    assert orders.tags == ("finance",)
    assert orders.unique_key == ("order_id",)
    assert orders.path == "models/marts/orders.sql"  # POSIX even from a Windows manifest
    assert orders.sources == ()
    # sources are reported as schema.table of the lake, not by their dbt source name
    assert infos[0].sources == ("landing.crm_customers",)
    assert infos[1].sources == ("raw.orders",)
    assert infos[3].depends_on == ("marts.orders", "staging.stg_customers")
    assert manifest.project_name == "shop"
    assert manifest.models["marts.orders"].selector == "shop.marts.orders"


def test_select_syntax(manifest: Manifest) -> None:
    assert len(manifest.select(None)) == 4
    assert ids(manifest.select(["staging.*"])) == ["staging.stg_customers", "staging.stg_orders"]
    assert ids(manifest.select(["marts.orders"])) == ["marts.orders"]
    assert ids(manifest.select(["orders"])) == ["marts.orders"]
    assert ids(manifest.select(["stg_*"])) == ["staging.stg_customers", "staging.stg_orders"]
    assert ids(manifest.select(["+orders"])) == ["staging.stg_orders", "marts.orders"]
    assert ids(manifest.select(["stg_orders+"])) == [
        "staging.stg_orders",
        "marts.orders",
        "marts.customers",
    ]
    assert ids(manifest.select(["+orders+"])) == [
        "staging.stg_orders",
        "marts.orders",
        "marts.customers",
    ]
    assert ids(manifest.select(["tag:finance"])) == ["marts.orders"]
    # the result is always in execution order, whatever the order of the selectors
    assert ids(manifest.select(["customers", "stg_customers"])) == [
        "staging.stg_customers",
        "marts.customers",
    ]


def test_select_exclude(manifest: Manifest) -> None:
    assert ids(manifest.select(None, ["marts.*"])) == [
        "staging.stg_customers",
        "staging.stg_orders",
    ]
    assert ids(manifest.select(["+customers"], ["tag:finance", "stg_orders"])) == [
        "staging.stg_customers",
        "marts.customers",
    ]


@pytest.mark.parametrize("selector", ["nope", "tag:nope", "raw.*"])
def test_select_without_match_is_an_error(manifest: Manifest, selector: str) -> None:
    with pytest.raises(ConfigError, match="matches no models"):
        manifest.select([selector])
    with pytest.raises(ConfigError, match="matches no models"):
        manifest.select(None, [selector])


@pytest.mark.parametrize("selector", ["", "+", "  "])
def test_invalid_selectors(manifest: Manifest, selector: str) -> None:
    with pytest.raises(ConfigError, match="selector"):
        manifest.select([selector])


def test_resolve_and_ambiguity() -> None:
    data = sample_manifest()
    # A staging model aliased to the name of a mart: staging.orders and marts.orders.
    clash = model_node("stg_orders_v2", "staging", alias="orders")
    data["nodes"][clash["unique_id"]] = clash
    manifest = parse_manifest(data, lake="lake")

    assert manifest.get("marts.orders").id == "marts.orders"
    assert manifest.get("stg_orders_v2").id == "staging.orders"  # by dbt model name
    assert manifest.resolve("unknown") is None
    assert manifest.resolve("raw.orders") is None
    with pytest.raises(ConfigError, match=r"ambiguous \(marts.orders, staging.orders\)"):
        manifest.resolve("orders")
    with pytest.raises(NotFoundError, match="model 'unknown' not found"):
        manifest.get("unknown")


def test_two_models_building_one_relation_are_rejected() -> None:
    data = sample_manifest()
    clash = model_node("orders_copy", "marts", alias="orders")
    data["nodes"][clash["unique_id"]] = clash
    with pytest.raises(ConfigError, match=r"both build marts.orders"):
        parse_manifest(data, lake="lake")


def test_tests_follow_their_models(manifest: Manifest) -> None:
    def names(selected: list[str]) -> list[str]:
        return sorted(t.name for t in manifest.tests_for(selected))

    # attached tests follow their model even when they also read an unselected one;
    # the singular test needs every model it reads; tests on sources never run
    assert names(["marts.orders"]) == [
        "not_null_orders_order_id",
        "relationships_orders_customers",
    ]
    assert names(["marts.customers"]) == []
    assert names(["marts.orders", "marts.customers"]) == [
        "assert_totals_match",
        "not_null_orders_order_id",
        "relationships_orders_customers",
    ]
    by_name = {t.name: t for t in manifest.tests}
    assert by_name["relationships_orders_customers"].severity == "warn"
    assert by_name["not_null_orders_order_id"].severity == "error"
    assert by_name["not_null_orders_order_id"].attached == "marts.orders"
    assert by_name["source_not_null_raw_orders_id"].attached is None


@pytest.fixture
def transform(tmp_path: Path, manifest: Manifest) -> DbtTransformProject:
    create_project(tmp_path / "p")
    context = DbtContext(load_dbt_project(tmp_path / "p"), {"region": "eu"})
    return DbtTransformProject(context, manifest)


def test_model_id(transform: DbtTransformProject) -> None:
    assert transform.model_id("orders") == "marts.orders"
    assert transform.model_id("staging.stg_orders") == "staging.stg_orders"
    assert transform.model_id("raw.orders") is None
    assert transform.model_id("nope") is None
    assert [m.id for m in transform.select(["marts.*"], ["customers"])] == ["marts.orders"]
    assert transform.models()[0].id == "staging.stg_customers"


def test_render_check_sql(transform: DbtTransformProject) -> None:
    sql = (
        "select * from {{ ref('orders') }} o join {{ ref('staging.stg_customers') }} c using (id)\n"
        "join {{ source('raw', 'customers') }} s using (id)\n"
        "join {{ source('raw', 'undeclared') }} u using (id)\n"
        "where region = '{{ var('region') }}' and currency = '{{ var('currency') }}'"
        " and x = {{ var('missing', 7) }};\n"
    )
    rendered = transform.render_sql(sql, lake="lake", where="check c")
    assert '"lake"."marts"."orders" o' in rendered
    assert '"lake"."staging"."stg_customers" c' in rendered
    # a declared source resolves to its schema/identifier, an undeclared one is used as is
    assert '"lake"."landing"."crm_customers" s' in rendered
    assert '"lake"."raw"."undeclared" u' in rendered
    # pipeline vars override platybus.yml vars (currency: USD comes from the template)
    assert "region = 'eu' and currency = 'USD' and x = 7" in rendered
    assert not rendered.endswith(";")
    assert transform.sql_model_ids(sql, where="check c") == [
        "marts.orders",
        "staging.stg_customers",
    ]
    # ('schema', 'name') like the sql engine, ('package', 'name') like dbt
    two_args = "select 1 from {{ ref('marts', 'orders') }}, {{ ref('shop', 'customers') }}"
    assert transform.sql_model_ids(two_args, where="c") == ["marts.orders", "marts.customers"]
    assert transform.render_sql("select 1", lake="lake", where="c") == "select 1"


def test_render_check_sql_errors(transform: DbtTransformProject) -> None:
    with pytest.raises(ConfigError, match=r"check c: ref\('nope'\) refers to an unknown model"):
        transform.render_sql("select * from {{ ref('nope') }}", lake="lake", where="check c")
    with pytest.raises(ConfigError, match=r"check c: var\('nope'\) is not defined"):
        transform.render_sql("select {{ var('nope') }}", lake="lake", where="check c")
    with pytest.raises(ConfigError, match="check c:1: Jinja syntax error"):
        transform.render_sql("select {{ ref( }}", lake="lake", where="check c")
    with pytest.raises(ConfigError, match="check c: "):
        transform.render_sql("select {{ undefined_thing }}", lake="lake", where="check c")
    # the sandbox keeps templates away from Python internals
    with pytest.raises(ConfigError):
        transform.render_sql("{{ ''.__class__.__mro__ }}", lake="lake", where="check c")
    # finding the models of a query must not fail on a variable that is not set
    assert transform.sql_model_ids("select {{ var('nope') }} from {{ ref('orders') }}", where="c")
