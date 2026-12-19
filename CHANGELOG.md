# Changelog

plantool is one file, `plan.py`, that a project copies. Each version below names the sha256 of its `plan.py`, so a
project can tell which copy it holds: `python3 -I plan.py doctor` compares the running copy with the version and
sha256 its `plan.toml` pins (README.md: "Versions and releases"). A version marked "(unreleased)" is still being
built; its release sets the date and the final sha256.

## 1.0.0 (unreleased)

The first version as a tool of its own, built from a baseline that checked one project's plan from inside it:
- `plan.toml` per project: step id patterns, kinds, project fields, decision statuses, scanned files, the git link
  and the plan history are configuration, so `plan.py` holds nothing of one project.
- `check`: the decision register and the mention grammar, readiness with typed blockers, externals and gates, the
  schedule checks, `may_change` read as git reads it, one clear line for a malformed file.
- The output contract: `--json` (schema `plan/1`) on every read command, fixed exit codes, the order rule; the typed
  graph on demand.
- Progress from evidence: the git link (`log`, `verify`, the gated `done`, `check --git`), `start`, `wait` and
  `resume`, `events.jsonl`, actual times and the remaining time (`times`), `status` and the decision queue,
  `tests-for`.
- The plan history in a git repository of the plan's own (`snapshot`, `diff`).
- Standalone use: `init`, `doctor`, `--version`, and the version and sha256 pin in `plan.toml`.
- Safe writes: every write atomic, verified front-matter edits, an idempotent `done`; read commands write nothing.

plan.py sha256: fed9e992c41f143529b5ec6eae613db889e930a99e5ff6e8e90c6b034b5101f2
