"""One call to the real model: `uv run --all-packages pytest -m live`."""

import pytest
from ticket_triage.client import OllamaClient, RequestError
from ticket_triage.triage import TriageConfig, triage

pytestmark = pytest.mark.live

# The text of T-046, a dev ticket with only one possible category.
TICKET = (
    "Please cancel our subscription at the end of the current period. We're winding the project\n"
    "down and won't need it after that. Nothing wrong with the app. Thank you."
)


def test_triage_of_a_cancellation() -> None:
    config = TriageConfig.from_env({})

    try:
        result = triage(OllamaClient(config.max_calls), TICKET, config)
    except RequestError as error:
        pytest.fail(f"the live test needs a running Ollama with {config.model}: {error}")

    assert result.problem is None
    assert result.output is not None
    assert result.output.category == "billing"
