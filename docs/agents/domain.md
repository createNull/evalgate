# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase. This repo is single-context: one glossary and one ADR folder for the whole codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root.
- **`docs/adr/`**: read the ADRs that touch the area you're about to work in. New ADRs copy `docs/adr/0000-template.md` and take the next number.
- **`docs/methods.md`**: the plain-language account of the statistical methods. Read it before working in `stats/` or `gate/`.

If any of these files don't exist, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and `/improve-codebase-architecture`) creates them lazily when terms or decisions actually get resolved.

## File structure

```
/
├── GLOSSARY.md
├── docs/
│   ├── adr/
│   │   ├── 0000-template.md
│   │   └── 0001-decision-rule.md
│   └── methods.md
└── src/evalgate/
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0001 (decision rule), but worth reopening because…_
