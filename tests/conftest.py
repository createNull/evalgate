"""Test-suite configuration."""

# pytester drives nested pytest runs in the plugin tests. Enabled here because pytest only
# allows `pytest_plugins` in the top-level conftest (docs.pytest.org, writing plugins).
pytest_plugins = ["pytester"]
