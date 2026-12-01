"""JSON report of an Aggregation, tagged with its own schema name."""

import json
from typing import Final

from evalgate.aggregate import Aggregation

REPORT_SCHEMA: Final = "evalgate.aggregate/v1"


def render_json(aggregation: Aggregation) -> str:
    """Render the aggregation as indented JSON with a trailing newline."""
    payload = {"schema": REPORT_SCHEMA, **aggregation.model_dump(mode="json")}
    # allow_nan=False: NaN/Infinity aren't JSON; fail instead of writing them.
    return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
