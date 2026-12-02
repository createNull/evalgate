"""pytest plugin: repeats tests as trials and writes evalgate results JSONL.

Loaded through the `pytest11` entry point; inert unless `--evalgate-out` is given.
"""

from evalgate.pytest_plugin._core import (
    evalgate_record,
    evalgate_trial,
    pytest_addoption,
    pytest_collection_modifyitems,
    pytest_configure,
    pytest_generate_tests,
    pytest_runtest_makereport,
    pytest_runtest_setup,
    pytest_sessionfinish,
    pytest_terminal_summary,
)

__all__ = [
    "evalgate_record",
    "evalgate_trial",
    "pytest_addoption",
    "pytest_collection_modifyitems",
    "pytest_configure",
    "pytest_generate_tests",
    "pytest_runtest_makereport",
    "pytest_runtest_setup",
    "pytest_sessionfinish",
    "pytest_terminal_summary",
]
