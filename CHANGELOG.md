# Changelog

plantool is one file, `plan.py`, that a project copies. Each version below names the sha256 of its `plan.py`, so a
project can tell which copy it holds: `python3 -I plan.py doctor` compares the running copy with the version and
sha256 its `plan.toml` pins (README.md: "Versions and releases"). A version marked "(unreleased)" is still being
built; its release sets the date and the final sha256.

## 1.0.1 (2026-12-19)

- `[git] run_commits = "steps"`: each run's commits (`log --run N`, `verify --run N`) span its first step commit to
  its last, for a branch that several plans share; the default `"branch"` keeps 1.0.0's commits of a run.

plan.py sha256: d05dbe8090355d63a0a5cc8b60ee474f617e374a651c6b370700b8553024f2a9

## 1.0.0 (2026-12-19)

The first version as a tool of its own, built from a baseline that checked one project's plan from inside it:
- `plan.toml` per project: step id patterns, kinds, project fields, decision statuses, scanned files, the git link
  and the plan history are configuration, so `plan.py` holds nothing of one project.
- `check`: the decision register and the mention grammar, readiness with typed blockers, externals and gates, the
  schedule checks, `may_change` read as git reads it, one clear line for a malformed file.
- Decision references: `{D2}` in a text instead of a restated value; `check` validates it, `brief` shows the
  decision's value in its place (`brief --raw`: the text as written).
- Brief size: `brief` ends with the bytes and estimated tokens of the brief and of the files every agent also reads
  (`[brief] also_read`, default `rules.md`), also in `brief --json`, and warns above `[brief] max_tokens`.
- The output contract: `--json` (schema `plan/1`) on every read command, fixed exit codes, the order rule; the typed
  graph on demand.
- Progress from evidence: the git link (`log`, `verify`, the gated `done`, `check --git`), `start`, `wait` and
  `resume`, `events.jsonl`, actual times and the remaining time (`times`), `status` and the decision queue,
  `tests-for`.
- The plan history in a git repository of the plan's own (`snapshot`, `diff`).
- Standalone use: `init`, `doctor`, `--version`, and the version and sha256 pin in `plan.toml`; tested end to end
  on a new project through the command line, from `init` to `verify` and the remaining time.
- Agent instructions: `agents-md` prints the block for a project's `AGENTS.md` or `CLAUDE.md` (at most 10 lines), and
  `skill/SKILL.md` is a portable skill with the agents' steps.
- Safe writes: every write atomic, verified front-matter edits, an idempotent `done`; read commands write nothing.
- A plan folder that the project repository tracks: its files are the plan's own, so `V-SCOPE` and `V-LEFTOVER`
  never flag them, and a commit of plan files alone is no `V-ORPHAN` (`verify` and `log` count it as "plan only").
- `done.toml` entries may carry `kind` and `hours`, which count for `times`; `check` validates them.

plan.py sha256: 3f555d6d7537ffe71d46a53116d9f8850dbab349eaea2bb3743e70b982159604
