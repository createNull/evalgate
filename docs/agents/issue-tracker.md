# Issue tracker: PLAN.md

Tickets for this repo are task entries in `PLAN.md` at the repo root: one checklist, worked top to bottom. `PLAN.md` is local and gitignored, so its contents stay out of commits, PRs and public docs. GitHub Issues are not used.

## Task entries

Tasks sit under `## 4. Tasks`, grouped by `### Milestone E<n> — <name> · <weeks> · ~<hours>` headings. One ticket is one entry:

```markdown
- [ ] **T5.2 Triage component** `[sonnet]` · 2 h
  - **Read first:** the docs and files to read before starting.
  - **Do:** what to build.
  - **Done when:** the checkable completion criterion.
  - **Commit:** `feat(example): triage component with mutation switches`
```

- **Id:** `T<milestone>.<n>`. Ids are permanent: other tasks, ADRs and PRs cite them ("since T3.3"), so a new task takes the next free number in its milestone and existing tasks keep theirs.
- **Owner tag:** `[haiku]`, `[sonnet]`, `[main]` or `[Laur]`, as defined in the Delegation table in `CLAUDE.md`. A task may carry two (`[sonnet]` + `[Laur]`).
- **Commit:** the conventional-commit message, which is also the PR title.
- **Checkpoint:** ``- [ ] **CHECKPOINT E<n>** `[Laur]` `` closes a milestone. It is a hard stop: Laur signs it off before the next milestone starts.
- **Done:** `[x]`, ticked only when the task's Done-when passes and its PR is squash-merged.

## Operations

- **Publish to the issue tracker**: add a task entry to the right milestone, with the next free id, an owner tag and the sub-bullets above. Work too big for one PR becomes several entries.
- **Fetch a ticket**: tickets are named by id. Find one with `grep -n '\*\*T5\.2 ' PLAN.md` and read the whole entry.
- **List open tickets**: `grep -n '^- \[ \] \*\*' PLAN.md`. The first unchecked entry is the next one to work.
- **Comment**: add a `- **Note (<source>):** …` sub-bullet, as in `**Note (from T3.3):**`.
- **Triage state**: a `- **Status:** <role>` sub-bullet with a string from `docs/agents/triage-labels.md`, replaced when the state changes.
- **Blocking**: a `- **Blocked by:** T5.0, T5.1` sub-bullet. A ticket is unblocked when every task it lists is ticked.
- **Close as done**: tick the box. **Close as won't-do**: leave the box unticked, set `**Status:** wontfix` and give the reason in a Note.

## Wayfinding operations

Used by `/wayfinder`.

- **Map**: a `### Wayfinder W<n> — <effort>` section under `## 4. Tasks`, holding the Notes / Decisions-so-far / Fog body.
- **Child ticket**: a task entry inside that section, id `W<n>.<m>`, with a `- **Type:**` sub-bullet (`research`, `prototype`, `grilling` or `task`).
- **Blocking**: `**Blocked by:**`, as above.
- **Frontier**: the open, unblocked, unclaimed children; the first in order wins.
- **Claim**: set `**Status:** claimed` before any work.
- **Resolve**: add a `- **Answer:** …` sub-bullet, tick the entry, then append a pointer (gist + id) to the map's Decisions-so-far.
