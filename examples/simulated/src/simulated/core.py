"""Pure NumPy core: draws per-case probabilities and trial outcomes from one seed.

Stream layout: `SeedSequence(seed).spawn(3)` gives three independent generators:
  0. per-case parameters: p_i, base latency, base cost, then a permutation of the cases
     (the first k of it are the degraded cases). Nothing here depends on delta, fraction
     or latency_factor, so the baseline and the true probabilities do not change with them.
  1. baseline trials: uniforms, latency noise, cost noise, always drawn in that order.
  2. candidate trials: same draws from an independent stream. The uniforms do not depend on
     delta, so raising delta can only turn candidate passes into failures.
"""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

# Sigmas of the lognormal distributions (natural-log scale), kept in one place.
LATENCY_MEDIAN_MS = 1000.0
COST_MEDIAN_USD = 0.002
LATENCY_CASE_SIGMA = 0.5  # spread of per-case base latency
COST_CASE_SIGMA = 0.5  # spread of per-case base cost
LATENCY_TRIAL_SIGMA = 0.2  # per-trial multiplicative noise
COST_TRIAL_SIGMA = 0.1

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]


@dataclass(frozen=True)
class SimConfig:
    """Simulation parameters. Invalid values raise ValueError."""

    cases: int
    trials: int
    seed: int
    beta_a: float = 2.0
    beta_b: float = 0.5
    delta: float = 0.0
    fraction: float = 1.0
    latency_factor: float = 1.0
    latency_trial_sigma: float = LATENCY_TRIAL_SIGMA

    def __post_init__(self) -> None:
        if self.cases < 1:
            raise ValueError(f"cases must be >= 1, got {self.cases}")
        if self.trials < 1:
            raise ValueError(f"trials must be >= 1, got {self.trials}")
        if self.seed < 0:
            raise ValueError(f"seed must be >= 0, got {self.seed}")
        for name in ("beta_a", "beta_b"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value > 0):
                raise ValueError(f"{name} must be finite and > 0, got {value}")
        if not (math.isfinite(self.delta) and 0.0 <= self.delta <= 1.0):
            raise ValueError(f"delta must be in [0, 1], got {self.delta}")
        if not (math.isfinite(self.fraction) and 0.0 <= self.fraction <= 1.0):
            raise ValueError(f"fraction must be in [0, 1], got {self.fraction}")
        if not (math.isfinite(self.latency_factor) and self.latency_factor > 0):
            raise ValueError(f"latency_factor must be finite and > 0, got {self.latency_factor}")
        if not (math.isfinite(self.latency_trial_sigma) and self.latency_trial_sigma > 0):
            raise ValueError(
                f"latency_trial_sigma must be finite and > 0, got {self.latency_trial_sigma}"
            )


@dataclass(frozen=True)
class VariantTrials:
    """Trial arrays of shape (cases, trials) for one variant."""

    outcomes: BoolArray
    latency_ms: FloatArray
    cost_usd: FloatArray


@dataclass(frozen=True)
class SimResult:
    config: SimConfig
    p_baseline: FloatArray  # shape (cases,)
    p_candidate: FloatArray  # shape (cases,)
    degraded: BoolArray  # shape (cases,), which cases the candidate degrades
    baseline: VariantTrials
    candidate: VariantTrials

    @property
    def true_mean_drop(self) -> float:
        """mean(p - p'); below fraction * delta when clipping at 0 happens."""
        return float(np.mean(self.p_baseline - self.p_candidate))


def _draw_trials(
    rng: np.random.Generator,
    base_latency: FloatArray,
    base_cost: FloatArray,
    p: FloatArray,
    trials: int,
    latency_factor: float,
    latency_trial_sigma: float,
) -> VariantTrials:
    shape = (p.shape[0], trials)
    uniforms = rng.random(shape)
    latency_noise = rng.lognormal(0.0, latency_trial_sigma, shape)
    cost_noise = rng.lognormal(0.0, COST_TRIAL_SIGMA, shape)
    with np.errstate(over="ignore"):  # a huge latency_factor overflows; checked just below
        latency_ms = base_latency[:, None] * latency_noise * latency_factor
    if not np.all(np.isfinite(latency_ms)):
        raise ValueError(f"latency_factor {latency_factor} makes latency overflow to infinity")
    return VariantTrials(
        outcomes=uniforms < p[:, None],
        latency_ms=latency_ms,
        cost_usd=base_cost[:, None] * cost_noise,
    )


def simulate(config: SimConfig) -> SimResult:
    """Draw a baseline and a candidate run for `config`; fully determined by `config`."""
    param_ss, base_ss, cand_ss = np.random.SeedSequence(config.seed).spawn(3)
    rng = np.random.default_rng(param_ss)
    cases = config.cases
    p = rng.beta(config.beta_a, config.beta_b, cases)
    base_latency = rng.lognormal(math.log(LATENCY_MEDIAN_MS), LATENCY_CASE_SIGMA, cases)
    base_cost = rng.lognormal(math.log(COST_MEDIAN_USD), COST_CASE_SIGMA, cases)
    order = rng.permutation(cases)  # drawn regardless of fraction

    n_degraded = math.floor(config.fraction * cases + 0.5)
    degraded = np.zeros(cases, dtype=np.bool_)
    degraded[order[:n_degraded]] = True
    p_candidate = np.where(degraded, np.maximum(p - config.delta, 0.0), p)

    baseline = _draw_trials(
        np.random.default_rng(base_ss),
        base_latency,
        base_cost,
        p,
        config.trials,
        1.0,
        config.latency_trial_sigma,
    )
    candidate = _draw_trials(
        np.random.default_rng(cand_ss),
        base_latency,
        base_cost,
        p_candidate,
        config.trials,
        config.latency_factor,
        config.latency_trial_sigma,
    )
    return SimResult(config, p, p_candidate, degraded, baseline, candidate)
