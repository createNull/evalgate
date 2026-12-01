"""Skeleton checks: packages import, the CLI runs, and the pytest plugin is registered."""

import importlib

import pytest
from typer.testing import CliRunner

from evalgate.cli import app

SUBPACKAGES = [
    "contract",
    "aggregate",
    "stats",
    "gate",
    "mutate",
    "judge",
    "report",
    "pytest_plugin",
]


@pytest.mark.unit
@pytest.mark.parametrize("name", SUBPACKAGES)
def test_evalgate_subpackage_imports(name: str) -> None:
    importlib.import_module(f"evalgate.{name}")


@pytest.mark.unit
def test_example_package_imports() -> None:
    importlib.import_module("ticket_triage")


@pytest.mark.unit
def test_cli_help_prints_usage() -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Usage" in result.output


@pytest.mark.unit
def test_pytest_plugin_is_registered(pytestconfig: pytest.Config) -> None:
    assert pytestconfig.pluginmanager.has_plugin("evalgate")
