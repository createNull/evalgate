"""`python -m simulated`: write baseline.jsonl and candidate.jsonl."""

import argparse
from collections.abc import Sequence
from pathlib import Path

from simulated.core import LATENCY_TRIAL_SIGMA, SimConfig, simulate
from simulated.records import write_results


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="simulated", description=__doc__)
    parser.add_argument("--cases", type=int, default=80)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--beta-a", type=float, default=2.0)
    parser.add_argument("--beta-b", type=float, default=0.5)
    parser.add_argument("--delta", type=float, default=0.0)
    parser.add_argument("--fraction", type=float, default=1.0)
    parser.add_argument("--latency-factor", type=float, default=1.0)
    parser.add_argument("--latency-trial-sigma", type=float, default=LATENCY_TRIAL_SIGMA)
    parser.add_argument("--out-dir", type=Path, default=Path("examples/simulated/out"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        config = SimConfig(
            cases=args.cases,
            trials=args.trials,
            seed=args.seed,
            beta_a=args.beta_a,
            beta_b=args.beta_b,
            delta=args.delta,
            fraction=args.fraction,
            latency_factor=args.latency_factor,
            latency_trial_sigma=args.latency_trial_sigma,
        )
        result = simulate(config)
        baseline, candidate = write_results(result, args.out_dir)
    except (ValueError, OSError) as exc:
        # E.g. an overflowing latency_factor, or --out-dir naming an existing file: exit 2.
        parser.error(str(exc))
    print(baseline)
    print(candidate)
    print(f"true mean drop: {result.true_mean_drop:.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
