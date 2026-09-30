from __future__ import annotations

import pytest

from platybus.config.secrets import mask, redact


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgres://bob:hunter2@db:5432/shop", "postgres://bob:***@db:5432/shop"),
        ("mysql://reader@crm:3306/crm", "mysql://reader@crm:3306/crm"),
        (
            "s3://bucket/p?endpoint=https://s3.example.com&secret=abc&region=eu",
            "s3://bucket/p?endpoint=https://s3.example.com&secret=***&region=eu",
        ),
        ("host=db user=bob password=hunter2 dbname=x", "host=db user=bob password=*** dbname=x"),
        (
            "failed to connect to postgres://u:p%40ss@h/db: timeout",
            "failed to connect to postgres://u:***@h/db: timeout",
        ),
        ("SECRET_ACCESS_KEY='xyz'", "SECRET_ACCESS_KEY='***'"),
        ("", ""),
        # regression: URLs without a netloc must keep their slashes
        ("sqlite:///data/legacy.sqlite", "sqlite:///data/legacy.sqlite"),
        ("sqlite:///x.db?password=p", "sqlite:///x.db?password=***"),
        ("https://h/a.csv?b=1&c=%20", "https://h/a.csv?b=1&c=%20"),
    ],
)
def test_mask(raw: str, expected: str) -> None:
    assert mask(raw) == expected


def test_mask_none() -> None:
    assert mask(None) == ""


def test_redact_known_values() -> None:
    assert redact("login failed for s3cr3t-token", ["s3cr3t-token"]) == "login failed for ***"
