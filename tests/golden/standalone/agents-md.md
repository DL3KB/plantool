## The plan
- The work follows the plan in `plan/`; run its tool as `python3 -I tools/plan.py <command>` (exit 0 ok, 1 findings, 2 usage error, 3 refused, 4 environment).
- Before any work on a step, read its brief first, `python3 -I tools/plan.py brief <step>`, and `plan/rules.md` (the plan's standing rules); then `python3 -I tools/plan.py start <step>`.
- You may run `brief`, `ready`, `run`, `who`, `tests-for`, `deps`, `affects`, `check`, `verify`, `status` and `decisions` (`--json`: one JSON document), and `start` and `done` for your own step.
- Change a step's status only through the tool, never by editing its file; `wait`, `resume`, `snapshot`, `--force` and `verify --record` are the orchestrator's.
- Change only the files the brief's `may_change` lists; `python3 -I tools/plan.py tests-for <changed paths>` names the tests to run.
- Commit with the trailer that names the step, `git commit -m "<subject>" --trailer "Plan-Step: <step>"`, then `python3 -I tools/plan.py done <step> <sha>`.
- If `start` or `done` refuses (exit 3), report what it names; never rewrite a commit to get past it. If `done` prints warnings (exit 0), name them in your report.
- `python3 -I tools/plan.py check` must pass (exit 0) before you report a step as finished.
