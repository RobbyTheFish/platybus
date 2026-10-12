from __future__ import annotations

import pytest

from platybus.config import Project
from platybus.errors import ConfigError, NotFoundError
from platybus_sqlmodels.dag import find_cycle, select, topological_order
from platybus_sqlmodels.models import load_models
from tests.unit.etl.conftest import Writer


def _clear_models(project: Project) -> None:
    for path in project.models_dir.rglob("*.sql"):
        path.unlink()


def test_template_models_discovered(project: Project) -> None:
    models = load_models(project)
    assert [m.id for m in models] == ["staging.stg_orders", "marts.sales_daily"]
    daily = models.get("marts.sales_daily")
    assert daily.materialized == "table"
    assert daily.depends_on == ["staging.stg_orders"]
    assert daily.rel_path == "models/marts/sales_daily.sql"
    stg = models.get("stg_orders")
    assert stg.sources == [("raw", "orders")]
    assert stg.materialized == "view"


def test_compile_resolves_ref_source_this_and_vars(project: Project, write: Writer) -> None:
    write(
        "models/marts/fx.sql",
        """
        {{ config(materialized='incremental', unique_key='day', tags=['fin', 'daily']) }}
        select day, revenue, '{{ var('currency') }}' as currency, {{ var('rate', 1.5) }} as rate
        from {{ ref('sales_daily') }} s join {{ source('raw', 'fx') }} f using (day)
        {% if is_incremental() %}where day > (select max(day) from {{ this }}){% endif %};
        """,
    )
    models = load_models(project, {"currency": "EUR"})
    fx = models.get("marts.fx")
    assert fx.tags == ["fin", "daily"]
    assert fx.unique_key == ["day"]
    first = models.compile(fx, lake="lake")
    assert '"lake"."marts"."sales_daily"' in first
    assert '"lake"."raw"."fx"' in first
    assert "'EUR' as currency" in first
    assert "1.5 as rate" in first
    assert "where day" not in first
    assert not first.endswith(";")
    incremental = models.compile(fx, lake="lake", incremental=True)
    assert 'select max(day) from "lake"."marts"."fx"' in incremental


def test_project_vars_used_by_default(project: Project, write: Writer) -> None:
    write("models/marts/v.sql", "select '{{ var('currency') }}' as c")
    models = load_models(project)
    assert "'USD'" in models.compile(models.get("v"), lake="lake")


def test_missing_var_is_an_error_on_compile(project: Project, write: Writer) -> None:
    write("models/marts/v.sql", "select {{ var('nope') }} as c")
    models = load_models(project)  # parsing is lenient
    with pytest.raises(ConfigError, match=r"models/marts/v.sql: var\('nope'\) is not defined"):
        models.compile(models.get("v"), lake="lake")


def test_config_schema_override_and_root_models(project: Project, write: Writer) -> None:
    write("models/marts/moved.sql", "{{ config(schema='reporting') }} select 1 as x")
    write("models/top.sql", "select * from {{ ref('reporting.moved') }}")
    models = load_models(project)
    assert models.get("moved").id == "reporting.moved"
    assert models.get("top").id == "main.top"
    assert models.get("top").depends_on == ["reporting.moved"]


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        (
            "select * from {{ ref('nope') }}",
            r"models/marts/bad.sql: ref\('nope'\) refers to an unknown",
        ),
        ("{{ config(materialized='ephemeral') }} select 1", "materialized must be one of"),
        ("{{ config(colour='red') }} select 1", "does not support colour"),
        ("{{ config(unique_key='id') }} select 1", "only used by incremental"),
        ("select {{ 1 + }}", r"models/marts/bad.sql:1: Jinja syntax error"),
        ("{{ ''.__class__.__mro__ }}", "models/marts/bad.sql"),
    ],
)
def test_model_errors_name_the_file(
    project: Project, write: Writer, sql: str, message: str
) -> None:
    write("models/marts/bad.sql", sql)
    with pytest.raises(ConfigError, match=message):
        load_models(project)


def test_sandbox_blocks_python_internals(project: Project, write: Writer) -> None:
    write("models/marts/evil.sql", "{{ config.__globals__ }}")
    with pytest.raises(ConfigError):
        load_models(project)


def test_ambiguous_ref(project: Project, write: Writer) -> None:
    write("models/other/stg_orders.sql", "select 1 as x")
    with pytest.raises(ConfigError, match="ambiguous"):
        load_models(project)


def test_cycle_detection(project: Project, write: Writer) -> None:
    _clear_models(project)
    write("models/staging/a.sql", "select * from {{ ref('c') }}")
    write("models/staging/b.sql", "select * from {{ ref('a') }}")
    write("models/staging/c.sql", "select * from {{ ref('b') }}")
    with pytest.raises(ConfigError, match=r"cycle: staging\.\w -> .* \(models/staging/"):
        load_models(project)


def test_graph_helpers() -> None:
    graph = {"a": set(), "b": {"a"}, "c": {"b"}, "d": {"a"}}
    assert topological_order(graph) == ["a", "b", "d", "c"]
    assert find_cycle(graph) is None
    assert find_cycle({"x": {"y"}, "y": {"x"}}) == ["x", "y", "x"]


def test_selection_syntax(project: Project, write: Writer) -> None:
    _clear_models(project)
    write("models/staging/stg_a.sql", "select 1 as id")
    write("models/staging/stg_b.sql", "select 2 as id")
    write(
        "models/marts/m1.sql",
        "{{ config(tags=['x']) }} select * from {{ ref('stg_a') }}",
    )
    write("models/marts/m2.sql", "select * from {{ ref('m1') }} join {{ ref('stg_b') }} using (id)")
    models = load_models(project)

    def ids(*selectors: str, exclude: tuple[str, ...] = ()) -> list[str]:
        return [m.id for m in models.select(list(selectors), exclude)]

    assert ids("staging.*") == ["staging.stg_a", "staging.stg_b"]
    assert ids("marts.m1") == ["marts.m1"]
    assert ids("m2") == ["marts.m2"]
    assert ids("+m1") == ["staging.stg_a", "marts.m1"]
    assert ids("m1+") == ["marts.m1", "marts.m2"]
    assert ids("+m2") == ["staging.stg_a", "staging.stg_b", "marts.m1", "marts.m2"]
    assert ids("tag:x") == ["marts.m1"]
    assert ids("stg_*") == ["staging.stg_a", "staging.stg_b"]
    assert ids("+m2", exclude=("staging.*",)) == ["marts.m1", "marts.m2"]
    assert [m.id for m in models.select(None)] == [
        "staging.stg_a",
        "staging.stg_b",
        "marts.m1",
        "marts.m2",
    ]
    with pytest.raises(ConfigError, match="matches no models"):
        ids("nothing.*")


def test_select_function_directly() -> None:
    graph = {"s.a": set(), "s.b": {"s.a"}}
    chosen = select(graph, ["b+"], name_of=lambda n: n.split(".")[1], tags_of=lambda n: [])
    assert chosen == ["s.b"]


def test_get_unknown_model(project: Project) -> None:
    with pytest.raises(NotFoundError):
        load_models(project).get("marts.nope")
