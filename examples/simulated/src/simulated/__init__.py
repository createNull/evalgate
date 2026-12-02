"""Seeded synthetic eval target with known per-case pass probabilities."""

from simulated.core import SimConfig, SimResult, VariantTrials, simulate
from simulated.records import to_records, write_results

__all__ = [
    "SimConfig",
    "SimResult",
    "VariantTrials",
    "simulate",
    "to_records",
    "write_results",
]
