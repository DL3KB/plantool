---
name: plan
description: Work on a step of this project's plan with its plan tool, plan.py. Use it when you build, review or check a plan step, before you start one (brief, start), while you work (tests-for, check), when you commit and close it (the step trailer, done), and when you need the plan's state (ready, status).
allowed-tools: Bash(python3 -I tools/plan.py:*)
---

# Working on a plan step

`plan.py` is the project's plan tool, one Python file. Run it as `python3 -I tools/plan.py <command>`; if the project
keeps it elsewhere, use that path (and change `allowed-tools` above to match). The block in the project's AGENTS.md
or CLAUDE.md, which `plan.py agents-md` prints, names the exact command.

A build agent's steps:

1. `brief <step>` first: the step, what blocks it, the binding values of its decisions, the files it may change
   (`may_change`), its tests and its stop rules.
2. `start <step>`: refused (exit 3) while a dependency, an open decision or an external blocks the step; then report
   what it names and stop, instead of working around it.
3. Do the work, changing only the files `may_change` covers; `tests-for <changed paths>` lists the tests to run.
4. `git commit -m "<subject>" --trailer "Plan-Step: <step>"` (the trailer key is `[git] trailer` in plan.toml).
5. `done <step> <sha>`: checks the commit first, then records the step. If it refuses (exit 3), report the codes and
   files it names; never rewrite the commit and never use `--force`. If it prints warnings (exit 0, such as a file
   outside `may_change` or a missing trailer), name them in your report: the orchestrator judges them.
6. `check` must pass (exit 0) before you report the step as finished.

A review agent reads only: `brief <review step>`, `verify --run <n> --json` (the run's commits against the plan) and,
when the plan keeps its history in a git repository of its own (`[history] vcs = "nested-git"`), `diff --run <n>
--stat` (what the run changed in the plan).

Change a step's status only through the tool, never by editing its file. Every read command (`ready`, `run`, `who`,
`deps`, `verify`, `status`, ...) takes `--json`: one JSON document, schema `plan/1`. Exit codes: 0 ok, 1 findings,
2 usage or configuration error, 3 refused, 4 environment (git missing, for instance). The details are in the
README.md of plantool, where plan.py comes from: the commands, plan.toml and the exit codes.
