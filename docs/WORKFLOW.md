# How the workflow works

Every rule in the prompts was added after a local model actually shipped that defect. Small local models fail in
predictable ways, and the workflow closes each one.

## Files in `.pi-loop/`

All state lives in one hidden `.pi-loop/` directory in the project root. On the first run after upgrading from the old root-level layout, pi-loop moves legacy `PLAN.*` files there; when a git repo does not ignore `.pi-loop/` yet, it adds `.pi-loop/` to `.git/info/exclude` so `git status` and `git ls-files --others --exclude-standard` stay clean.

| File | Written by | Purpose |
|---|---|---|
| `.pi-loop/PLAN.task.md` | pi-loop | The original task text, saved for Slice 1's plan review |
| `.pi-loop/PLAN.slice.md` | pi-loop | The popped `## Slice` section for Slice 2+ so plan review checks against that slice, not the whole task |
| `.pi-loop/PLAN.md` | planner | Context (facts with quoted proof), Requirements table, Edge cases, Logging, checkbox Steps, Verify, Blockers |
| `.pi-loop/PLAN.notes.md` | planner | Working memory that survives context compaction: requirements, verified facts, rehearsal output |
| `.pi-loop/PLAN.files/<path>` | planner | Full content of new or largely rewritten files. Code is written once and the executor copies it, never retypes it |
| `.pi-loop/PLAN.rehearsal/` | planner | Scratch copy of the project where the whole plan is applied and Verify is run before `.pi-loop/PLAN.md` is written |
| `.pi-loop/PLAN.next.md` | planner | Later slices of a big task, as ready-to-plan `## Slice N:` sections |
| `.pi-loop/PLAN.done-N.md` | pi-plan | Finished plans, archived when the next slice is planned |

## The three roles

**Planner** (`planner.md`, Qwen4 35B-A3B, thinking high; Swift 27B at medium before 2026-12-05; tools read/grep/find/ls/write/edit/bash)
- *Small scope first.* One plan covers at most 3 requirements, 5 steps and ~150 changed lines. Anything bigger goes to
  `.pi-loop/PLAN.next.md`. Every big plan in testing shipped untested, broken code.
- *Quote, don't claim.* Every fact in Context carries the literal output of a command it ran.
- *Rehearsal.* It applies the plan in `.pi-loop/PLAN.rehearsal/` and runs Verify there. Don't trust a "Rehearsed" line on its
  own: one planner wrote a fabricated rehearsal with invented outputs. Check `.pi-loop/PLAN.notes.md` for the real output.
- *Mandatory logging.* Every feature emits a named log line to `logs/run.log`, and a `--selftest` mode exercises it.
  Verify then greps the log. This is how a small executor proves something ran, instead of claiming it.
- *No vague steps.* A step that names only a file and a goal is invalid. Each step needs either a unique anchor plus
  the exact code, or "Copy .pi-loop/PLAN.files/X to X".

**Reviewer** (`reviewer.md`, a fresh Qwen4 session, thinking high)
- Reviews the code *as it will be*: the `.pi-loop/PLAN.files/` versions, not the old files (otherwise it raises false alarms).
- Every finding needs a proof command and its output. With no evidence, the finding is dropped.
- It may only ADD a corrections block and one step above `## Verify`. In an earlier version it deleted and renumbered
  the plan's steps.
- With Swift, higher thinking (high/xhigh) did not review better than medium. Qwen4 runs at high because its medium
  is only a ~4K-token thinking budget.

**Executor** (`executor.md`, Qwen4 35B-A3B, thinking high; Inkling 2 Mini briefly on 2026-12-05, Ornith 9B before)
- Follows the plan, ticks a box only with proof, and lets corrections override listings.
- Bounds every command with `timeout` and `| tail`. It must never use `find /`: one model walked the whole disk for
  hours.
- When the same failure happens twice, it changes approach. After 3 different approaches, it writes a Blocker and stops.
- Thinking `low` beat `off`: `off` wrote more visible text and made more edit mistakes, so it wasn't faster.

## Practical tips

- Read `.pi-loop/PLAN.md` and the review before running `pi-exec` on anything important.
- To send feedback after a run, use `pi-pe "<feedback as a task>"`, not `pi-exec "<feedback>"`. When an old, fully
  ticked `.pi-loop/PLAN.md` is present, the executor re-runs the old Verify and ignores the feedback.
- When scripting with `-p`, add `< /dev/null` (or the cmd equivalent `<nul`). With stdin left open, Pi waits forever
  and sends no request.
- `environment.md` is the cheapest fix you have: every time a model guesses wrong about your PC (python3, a taken port,
  a tool path), write the fact there.
