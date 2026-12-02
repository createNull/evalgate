"""Conversion of simulation arrays to evalgate result records and JSONL files."""

from collections.abc import Iterator
from pathlib import Path

from evalgate.contract import SCHEMA_ID, ResultRecord
from simulated.core import SimResult, VariantTrials

SUITE = "simulated"


def to_records(trials: VariantTrials, variant: str, seed: int) -> Iterator[ResultRecord]:
    """One record per (case, trial), in case then trial order."""
    n_cases, n_trials = trials.outcomes.shape
    for i in range(n_cases):
        for t in range(n_trials):
            yield ResultRecord.model_validate(
                {
                    "schema": SCHEMA_ID,
                    "run_id": f"sim-seed{seed}-{variant}",
                    "suite": SUITE,
                    "variant": variant,
                    "case_id": f"case-{i + 1:04d}",
                    "trial": t,
                    "metrics": {
                        "correct": bool(trials.outcomes[i, t]),
                        "latency_ms": float(trials.latency_ms[i, t]),
                        "cost_usd": float(trials.cost_usd[i, t]),
                    },
                }
            )


def write_results(result: SimResult, out_dir: Path) -> tuple[Path, Path]:
    """Write baseline.jsonl and candidate.jsonl into `out_dir` (created if needed)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for variant, trials in (("baseline", result.baseline), ("candidate", result.candidate)):
        path = out_dir / f"{variant}.jsonl"
        lines = (r.to_json_line() + "\n" for r in to_records(trials, variant, result.config.seed))
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.writelines(lines)
        paths.append(path)
    return paths[0], paths[1]
