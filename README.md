# plantool

A plan checker and progress tool for agent-built projects: one Python file, `plan.py` (standard library only), plus
one `plan.toml` per project. It checks a plan of small step files against its decisions, file scopes, references and
schedule, says what is ready and why, and verifies "done" against git.

**Status:** version 1 is being built step by step. `plan.py` is still the baseline that v1 starts from (v0): it reads
the layout below and ignores `plan.toml`. This file grows with every step.

## Run it

    python3 -I plan.py [--plan DIR] <command> ...

Python 3.11 or newer (for `tomllib`); nothing to install. Without `--plan` the baseline uses `../plan`, relative
to the folder that holds `plan.py`.

## A plan folder (baseline layout)

| File | Holds |
| --- | --- |
| `decisions.toml` | `[[decision]]`: `id`, `value`, `status` (`binding`, `superseded`, `open`, `orchestrator`, `info`), `meaning`, `date`; optional `aliases`, `superseded_by` |
| `steps/<id>.md` | one step: TOML front matter between `+++` lines, then its text |
| `stages/*.toml` | `[[stage]]` and `[[run]]` tables (a run lists its steps in order); `order = [...]` orders the stages |
| `done.toml` | `[[step]]` entries for steps finished before the plan folder existed |
| `rules.md`, `own-calls.md`, `data.md`, `mockups.md`, `checklists/*.md` | text that `check` scans for decision mentions |
| `plan.toml` | the project's configuration for v1 (the baseline ignores it) |

## Commands (baseline)

| Command | Does |
| --- | --- |
| `check [--stage S] [--scan FILE ...]` | validates everything; prints `ERROR:` and `warning:` lines, then a summary line |
| `ready [--all]` | open steps whose dependencies are done, in run order; `--all` adds the blocked ones |
| `brief <step>` | what a build agent reads: the step, its dependencies, its decisions' binding values |
| `done <step> <sha>` | marks a step done (front matter and change log) |
| `who <path>` | the steps whose `may_change` covers a path |
| `affects <id>`, `deps <step>`, `run <n>` | queries over decisions, dependencies and runs |
| `graph [--out DIR]` | writes graph.json and graph.md |
| `snapshot <label>` | copies the plan into `.history/` |
| `notes <old-plan.md>` | one-time conversion helper |

Exit codes (baseline): 0 ok; 1 errors found, or an unknown step or run; 2 usage error.

## Tests

    python3 -I -m unittest discover -s tests

Run from the repository root; `unittest` only; the suite stays under 60 s.

- `tests/plantest.py`: shared helpers. `PlanTestCase.fixture(name)` copies a fixture into a temporary folder,
  `plan(dir, ...)` runs `python -I plan.py --plan dir ...`, `assertGolden(rel, text)` compares with
  `tests/golden/<rel>`; also readers for check, ready and who output and scratch git repositories.
- `tests/golden/`: expected outputs. `PLAN_UPDATE_GOLDEN=1 python3 -I -m unittest discover -s tests` rewrites them;
  a commit that changes goldens lists them in its message.
- Known defects of the baseline are tests marked `@unittest.expectedFailure`, each naming the step that fixes it;
  that step removes the marker (an unexpected success fails the suite).
- `tests/local/` (git-ignored) may hold a real project's data for local regression tests; they skip when it is
  missing. Nothing from a real project is committed.

`tests/fixtures/` holds synthetic plan folders in the baseline layout, each with the `plan.toml` v1 will read:

| Fixture | Holds | Shows (baseline) |
| --- | --- | --- |
| `two-step` | a valid plan: T-1 done in done.toml, T-2 open with a kind of its own and no Unity-style fields; a two-line plan.toml | 5 errors and 5 warnings on a valid plan |
| `d1` | an open decision, an open external need, a free-text need | the blocked steps are listed as READY |
| `d2` | wrong values after `=`, `:`, `( )`, `„ “`, `→`; "D8 a short clip"; "LC2 Q1 b" against "Q1 a, Q2 a" | only the plain form is checked |
| `d3` | an alias equal to another decision's id; an alias used twice | no error; brief prints another decision's value |
| `d4` | done with a sha that does not exist | accepted |
| `d5` | a dependency on a dropped step (and one on a dropped step that names its replacement) | no error |
| `d6` | dependencies in a later run and later in the same run; a done step | no error |
| `d7` | `Assets/**/Foo.cs` and `**/Bar.cs` | they match `Assets/BarFoo.cs` and `Lib/FooBar.cs` |
| `d8` | a need, file globs and tests | dangling graph edges; `graph` writes into the plan |
| `d9` | two snapshots in one second | the second one crashes |
| `d10` | single-quoted strings in a step's front matter, then `done` | the step no longer parses |
| `minor-ids` | a mention of a step id that does not exist | not reported (only `C-<n>` ids are known) |
| `minor-look` | wrong values in `look`, `scenes` and `stop_rules` | only `stop_rules` is checked |
| `minor-notes` | a malformed notes.json | every command crashes |
| `rich-sample` | five steps, eight decisions, one stage, project fields, scanned files; invented content | a valid plan (0 errors, 0 warnings) for goldens |
