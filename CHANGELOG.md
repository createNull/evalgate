# Changelog

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-24

The first release.

### Added

- **Results format:** eval results as JSON Lines, with a [JSON Schema](contracts/evalgate-results-v1.schema.json), so that any eval runner can write them.
- **`evalgate gate`:** compares a candidate with a baseline under a policy file and returns PASS, FAIL or INCONCLUSIVE. It handles pass/fail metrics, latency and cost, and hard metrics that fail on a single violation. Reports in Markdown and JSON.
- **`evalgate report`:** summarizes one run and lists the flaky cases.
- **`evalgate mutate`:** checks the gate itself, with changes that are worse on purpose and with runs in which nothing changed.
- **`evalgate label` and `evalgate judge-agreement`:** check an LLM judge against a labels file. A metric that the policy marks with `requires_judge` counts only if the agreement is high enough.
- **pytest plugin:** runs every test several times and writes the results file.
- **GitHub Action:** runs the gate and posts its report on the pull request.
- **Examples and studies:** a simulated target with a [power and false-alarm study](docs/power.md), and a small LLM component on a local model with a [mutation study](docs/mutation-study/README.md).

[0.1.0]: https://github.com/createNull/evalgate/releases/tag/v0.1.0
