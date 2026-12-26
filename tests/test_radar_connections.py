"""Radar connections use explicit settings only. No network access here."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock
import sys

import pytest

from youzi.micro import ch


@pytest.fixture
def isolated_client(monkeypatch):
    for prefix in ("CH_", "CLICKHOUSE_"):
        for field in ("HOST", "PORT", "NATIVE_PORT", "USER", "PASSWORD", "PWD", "DB"):
            monkeypatch.delenv(prefix + field, raising=False)
    monkeypatch.setattr(ch, "_client", None)
    factory = Mock()
    monkeypatch.setitem(sys.modules, "clickhouse_driver", SimpleNamespace(Client=factory))
    return factory


def test_no_connection_with_missing_settings(isolated_client, monkeypatch):
    from core import ch_discovery_features, ch_query_gateway

    for get_password in (ch_discovery_features._password, ch_query_gateway._password):
        with pytest.raises(RuntimeError, match="CLICKHOUSE_PASSWORD"):
            get_password()
    with pytest.raises(RuntimeError, match="CLICKHOUSE_USER"):
        ch.query("SELECT 1")
    monkeypatch.setenv("CLICKHOUSE_USER", "example")
    monkeypatch.setenv("CH_PASSWORD", "fixture-only")
    with pytest.raises(RuntimeError, match="CH_USER"):
        ch.client()
    isolated_client.assert_not_called()


@pytest.mark.parametrize("prefix", ["CH_", "CLICKHOUSE_"])
def test_explicit_read_only_config(isolated_client, monkeypatch, prefix):
    for key, value in {"USER": "example", "PASSWORD": "fixture-only", "HOST": "local.invalid"}.items():
        monkeypatch.setenv(prefix + key, value)
    ch.client()
    options = isolated_client.call_args.kwargs
    assert options["settings"]["readonly"] == 1
    assert options["user"] == "example" and options["password"] == "fixture-only"
    assert options["host"] == "local.invalid"


def test_recent_radar_rows_use_configured_pool(monkeypatch):
    from core import l2_pg
    from youzi.rules import three_rules

    day = date.today().isoformat()
    rows = Mock(return_value=[("000000", day, 120, 90)])
    monkeypatch.setattr(l2_pg, "fetchall", rows)
    monkeypatch.setattr(three_rules, "ch_query", Mock(side_effect=AssertionError))
    assert three_rules._l2_two_days(["000000"], day)["000000"][:4] == (120, 0, 90, True)
    assert rows.call_args.args[1] == (["000000"], day, day)
