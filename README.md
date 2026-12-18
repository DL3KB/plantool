# plantool

A plan checker and progress tool for agent-built projects: one Python file, `plan.py` (standard library only), plus
one `plan.toml` per project. It checks a plan of small step files against its decisions, file scopes, references and
schedule, says what is ready and why, and verifies "done" against git.

**Status:** version 1 is being built step by step. Built so far: `plan.toml` with its schema, the finding record and
exit codes, the version gate, and the conversion helper moved to `convert/notes.py` (PT-3); the decision register and
the mention grammar (PT-4); readiness with typed blockers, the externals registry, gates and the schedule checks
(PT-5); `may_change` read as git reads it, companions and the lint of the entries (PT-6). The other commands still
behave as in the baseline (v0) until their steps; this file grows with every step.

## Run it

    python3 -I plan.py [--plan DIR] [--config FILE] <command> ...

Python 3.11 or newer (`tomllib`); nothing to install. Under an older Python, `plan.py` stops at once with exit 4 and
`plan.py needs Python 3.11+, found 3.9.6` (the file compiles under 3.9 so that this message can appear).

- **The plan folder:** `--plan DIR`, else `$PLAN_DIR`, else the nearest folder upwards from the working directory that
  holds a `plan.toml`, else `../plan` next to the folder that holds `plan.py` when that holds a `plan.toml` (a
  `tools/` + `plan/` layout); else exit 2.
- **The configuration:** `--config FILE`, else `$PLAN_CONFIG`, else `<plan folder>/plan.toml`; a plan folder without
  one is an error (exit 2). Flags win over the environment, the environment over the file, the file over defaults.

## A plan folder

| File | Holds |
| --- | --- |
| `plan.toml` | the project's configuration (below); the minimal one is two lines |
| `decisions.toml` | `[[decision]]`: `id`, `value`, `status` (names from `[decisions] status`), `meaning`, `date`; optional `aliases` (other names of the decision), `superseded_by` (required for a replaced status), `decided_by`; the register's rules are below |
| `externals.toml` | optional: `[[external]]` entries for what the plan waits for outside itself (below) |
| `steps/<id>.md` | one step: TOML front matter between `+++` lines (core and project fields, below), then its text |
| `stages/*.toml` | `[[stage]]` tables (`id`, `title`; optional `needs` and `gates`, external ids that count for every step of the stage) and `[[run]]` tables (a run lists its steps in order; optional `review` lenses and a `look` note); `order = [...]` orders the stages |
| `done.toml` | `[[step]]` entries for steps finished before the plan folder existed (the name is `[files] done`) |
| the files of `[files] scan` and `[[sections]]` | text that `check` scans; numbered sections that steps name |

**Step fields.** Core: `id`, `title`, `stage`, `run` (int), `kind`, `status` (`open`, `in_progress`, `waits`, `done`,
`dropped`: fixed), `commit`, `hours` (`[low, high]`), `depends_on` (step ids), `needs` (external ids in mode start),
`decisions` (decision ids), `may_change`, `tests`, `stop_rules`, all required; optional `gates` (external ids in mode
gate), `replaced_by` (a dropped step's successor, a step id), `wait` (a table: `on`, `note`). Project fields come
from `[fields]`. A field the schema does not know is a warning.

**externals.toml.** `[[external]]` entries: `id` (one word, no spaces), `title`, `kind` (`plan`, `approval`,
`resource`, `other`), `status` (`open`, `met`, `dropped`: fixed), `mode` (`start`, the default: it blocks the steps
that need it until it is met; `gate`: listed in brief, ready and run, never blocking); optional `since`, `met_on`,
`note`. Another plan's stage, a resource or a delivery is a start external; an approval that holds back only one item
(a model, an install, a measurement) is a gate.

## plan.toml

The minimal file:

    [ids]
    step = ['T-\d+']

Every other key has a default. An unknown key is a warning (`W-CONFIG-KEY`); a wrong type, a missing required key, a
bad pattern or malformed TOML stops every command with one line on stderr and exit 2.

| Key | Type, default | Meaning |
| --- | --- | --- |
| `[ids] step` | list of regexes, required | step id patterns: every step id must match one; a text mention of a matching id that is no step is a warning |
| `[steps] kinds` | list, `[]` | the allowed step kinds; empty: any kind |
| `[steps] need_may_change` | list of kinds, `[]` | an open step of these kinds without `may_change` is a warning |
| `[steps] proceed_past_waits` | list of kinds, `[]` | kinds that proceed past a waiting dependency: for them it is a note, not a blocker (such as `["review", "docs"]`) |
| `[steps] close_without_commit` | list of kinds, `[]` | kinds that may close without a commit (from PT-10) |
| `[fields] <name>` | inline table | a project field: `type` (`str`, `int`, `float`, `bool`, `list[str]`, `list[int]`, `list[float]`, `table`; required), `required` (false), `enum` (allowed values), `ref` (`step`, `decision` or a `[[sections]]` id: every value must exist), `text` (`check` reads it for mentions, ids and forbidden lines, like the body), `brief` (a label: shown on the brief's `Hours:` line), `brief_section` (a heading: shown as a brief section), `run` (shown in `run <n>` unless empty or `none`) |
| `[[sections]]` | `id`, `file`, `heading` required | numbered sections of a plan file: `heading` is a regex (multi-line) whose group 1 is the number; `name` (messages and the check summary; default: the id), `title` (the brief's heading), `prefix` (how `affects` and the graph name one, such as `S-3`), `mention` (a regex whose groups are numbers named in texts; each must exist) |
| `[decisions] letters` | string, `"abcde"` | answer letters; a choice value is letters joined by `+` |
| `[decisions] connectors` | list, `["+", "and", "or", ",", "/"]` | words and signs between letters in a mention such as `D2 a and c` (and between labelled sub-answers) |
| `[decisions] separators` | list, `[]` | signs that may stand between an id and its answer besides a space, such as `["=", ":", "(", "„", "\"", "→", "->"]` (`D2 = b`, `D2: b`, `D2 (b)`; several in a row are fine) |
| `[decisions] sub_answers` | regex, `""` | the labels of labelled sub-answers: with `'Q\d+'` the value `"Q1 a, Q2 b"` is checked per label (`L1 Q1 a`); empty: no labels |
| `[decisions] status` | table, `{binding = "in_force", open = "open", superseded = "replaced", info = "not_ours"}` | the plan's status names and what each means (`in_force`, `open`, `replaced`, `not_ours`); a `replaced` decision names `superseded_by`, may not be used, and its chain must end in force |
| `[decisions] deciders`, `decided_by` | list `["developer", "orchestrator"]`, table `{}` | who may decide, and the statuses that also say who decided (such as `{orchestrator = "orchestrator"}`): a decision's `decided_by` is its own field, else the one its status names, else the first decider |
| `[decisions] ignore` | string, `"plan-check: ignore"` | the ignore directive's marker (below) |
| `[files] scan` | list of paths or globs, `[]` | plan files `check` scans; a listed path that is missing is a warning |
| `[files] done` | string, `"done.toml"` | the file of steps finished before the plan folder existed |
| `[[forbid]]` | `pattern`, `message` | a line matching the regex is an error with that message |
| `[brief] preamble` | string, `""` | lines printed under the brief's title |
| `[brief] empty` | table, `{}` | the text for an empty `depends_on`, `decisions`, `may_change`, `tests` or `stop_rules` list (defaults: `nothing`, `none named`, `(nothing listed)`, `none listed`, `none`) |
| `[project] name`, `repo`, `branch` | strings, `""` | the name (graph title); the project repository relative to the plan folder (`who` takes paths under it), the integration branch (from PT-9) |
| `[git] companions` | list, `[]` | files that go with a covered file or folder, such as `["{path}.meta", "{dir}.meta"]` for Unity's `.meta` files (below); a template holds `{path}` or `{dir}` once, with plain text around it (else exit 2) |
| `[git] trailer`, `protected` | `"Plan-Step"`, `[]` | the git link (from PT-9) |
| `[history] vcs`, `track` | `"none"` (`nested-git`, `project-git`, `none`), `[]` | plan history (from PT-13) |
| `[tool] version`, `sha256` | strings, `""` | the plan.py this plan was checked with (from PT-15) |

## Commands

| Command | Does |
| --- | --- |
| `check [--stage S] [--scan FILE ...]` | validates everything; prints `warning:` and `ERROR:` lines, then a summary line (`N step files, N done entries, N decisions, N runs[, N <section name>s]; N errors, N warnings; N mentions checked, N suppressions`) |
| `ready [--all]` | the open steps without a blocker (`READY`), in plan order; `--all` adds the blocked ones. The step line keeps the baseline's layout (`waits for:` names the dependencies that block, `needs:` the raw needs); indented lines below it name the other blockers (`blocked by:`), the notes and the gates, each a list joined by `; ` |
| `brief <step>` | what a build agent reads: the step; for a step that is not done or dropped one line per blocker (`Blocked by: ...`), note (`Note: ...`) and gate (`Gate: ...`, with the external's title); its dependencies, its decisions' binding values, its sections, its project fields as `[fields]` says; a step that names an ambiguous alias gets no brief (exit 1, the error on stderr) |
| `done <step> <sha>` | marks a step done (front matter and change log) |
| `who <path>` | the steps whose `may_change` matches a path as git reads the entries (below), each with the first entry that matches; companions do not count here. The path is relative to the repository; an absolute path under `[project] repo` works too |
| `affects <id>`, `deps <step>`, `run <n>` | queries over decisions (the steps that name one or mention it in any text field), sections, dependencies and runs; `run` lists below each step that is not done or dropped its blockers (all of them), notes and gates |
| `graph [--out DIR]` | writes graph.json and graph.md |
| `snapshot <label>` | copies the plan into `.history/` |

**Exit codes:** 0 ok; 1 findings (check found an error; brief or affects met an ambiguous alias), or an unknown step
or run (until PT-8); 2 usage or configuration error; 3 refused state change; 4 environment (Python below 3.11).

## Readiness: blockers, notes and gates

One function (`Plan.readiness`) answers for `ready`, `brief` and `run`, and `check` applies the same rules to report
what is wrong in the plan. An open step is **READY** when it has no blocker. Each blocker is typed (`dep`, `decision`,
`external`, `waits`), names its id and gives a reason:

- `dep`: a dependency that is not done (open, in progress, unknown). A dropped dependency counts as the step its
  `replaced_by` leads to (and that one's, and so on); when a dropped step names no `replaced_by`, or the chain loops
  or reaches an unknown id, the dependency blocks and `check` reports `E-DEP-DROPPED`.
- `waits`: a dependency whose status is `waits`. For a step whose kind is in `[steps] proceed_past_waits` it is a
  **note** instead (listed, never blocking): a review goes ahead and leaves the waiting step to a later run.
- `decision`: a decision the step names in `decisions` (directly or by an alias) whose status means `open`; and a
  decision name the step uses that is ambiguous (`E-DECISION-ALIAS`: `brief` refuses that step too).
- `external`: a need of the step or of its stage that names an external in mode `start` that is not `met`, or that
  names no external at all: a prerequisite without status, which `check` warns about once per need (`W-NEED-TEXT`,
  saying how to convert it).

**Gates** are listed, never blocking: the step's and its stage's `gates`, and any external in mode `gate`, while it
is neither `met` nor `dropped`; a gate that names no external is listed too (`W-GATE-TEXT`). The mode of an external
decides; listing a gate external in `needs`, or a start external in `gates`, is `E-EXTERNAL-MODE`. A need on a
dropped external blocks for good (`E-NEED-DROPPED`). A name counts once, where it first blocks or is listed.

**Schedule checks** (`check`), for a step that is not done or dropped: a dependency that is not done may not come later
in the plan, in a later run or later in the same run (`E-DEP-ORDER`; a dropped dependency counts by its replacement).
`depends_on` may not form a cycle (`E-DEP-CYCLE`, found with `graphlib`; one error per cycle, with its path, such as
`T-1 → T-2 → T-1`).

## File scope: may_change

Each `may_change` entry is a git `:(glob)` pathspec relative to the repository root, and it matches the paths git
matches (the ones `git ls-files ':(glob)<entry>'` lists). One matcher serves every command that asks which entries
cover a path.

- `*` and `?` stay inside one path segment: `src/*.cs` covers `src/Lamp.cs`, not `src/a/Lamp.cs`. `?` is one byte of
  the path's UTF-8, as in git; a name that starts with a dot is nothing special; case counts.
- `**` as a whole segment crosses folders: `**/Bar.cs` at any depth, `Assets/**/Foo.cs` with no folder or any number
  of them in between (but not `Assets/BarFoo.cs`), `src/**` everything below `src/`, `**` everything.
- An entry without a wildcard covers that path and, as in git, everything below it.
- A trailing `/` means `/**` (`Assets/Bell/` is `Assets/Bell/**`). This is the one difference from git, which
  matches nothing below a wildcard entry such as `Assets/B*/`.

`check` reports the forms that read differently than they look, for every step, done ones included:

- `E-GLOB-SEGMENT`: a `**` glued to a name (`Widget**`, `**Widget`, `a**b`) or a run of three stars or more. Git
  splits an entry at its first wildcard and compares the text before it as it stands, so a glued `**` that is the
  entry's first wildcard reads as `**` (`Assets/Widget**` covers `Assets/Widget/Part.cs`), and anywhere else as `*`.
  The message says which, and how to write it: `Assets/Widget/**` for the folder, `Assets/Widget*` for the names that
  start with it.
- `E-GLOB-BAREDIR`: an entry without a wildcard that names a folder, because another entry shows a path below it or
  the repository's work tree has that folder (`[project] repo`, read only when it holds a `.git`). Write
  `<folder>/**`.
- `E-GLOB-SYNTAX`: a form git reads otherwise or refuses: `[` or `\` (a character class or an escape in git: write
  `?` for such a character), a leading `/` or `!` (no absolute paths, no exclusions), an empty, `.` or `..` segment,
  an empty entry (it matches nothing).

**Companions** (`[git] companions`) are files that go with a covered file or folder and need no entry of their own.
`{path}<text>` is the file that goes with a path an entry matches: with `{path}.meta`, `Assets/Lamp.cs.meta` goes
with `Assets/Lamp.cs`. `{dir}<text>` is the file that goes with a folder an entry covers as a whole, such as
`Assets/Fog` for `Assets/Fog/**`: with `{dir}.meta`, `Assets/Fog.meta`. A folder that merely holds a listed file is
not covered as a whole. Companions go one level deep (`Lamp.cs.meta.meta` is not covered), and a direct match comes
first. `who` lists direct matches only; the scope check of `verify` (from PT-10) counts companions.

## Decisions and their mentions

**The register.** Each decision has one id; `aliases` are other names for it. An alias that equals a decision id, or
that two decisions list, is an error when the plan loads (`E-DECISION-ALIAS`): it names no decision, `check` reports
it (and every step that names it), and `brief` of such a step stops with exit 1 instead of printing a value. A
replaced decision's `superseded_by` must be a decision; following the chain must end in a decision in force, without
a loop (`E-DECISION-CHAIN`).

**Mentions.** `check` reads every step's text, every field the schema marks `text = true` (the core `stop_rules`, and
project fields such as a free-text field), the files of `[files] scan` and `--scan` files. A mention is a decision id
or alias as a whole word, then a space or separators, then the answer, then a boundary (no letter, digit, `_` or `-`):

- a choice value (`D2 = "b+c"`): answer letters joined by connectors, such as `D2 b`, `D2 = b+c`, `D2 (c)`,
  `D2: „b and c“`; every letter must be in the value, else `E-MENTION-VALUE`;
- labelled sub-answers (`L1 = "Q1 a, Q2 b"`, with `[decisions] sub_answers`): `L1 Q1 a`, `L1: Q1 a, Q2 b`; each
  label must be in the value and its letters in that label's answer, else `E-MENTION-VALUE`;
- a text value (`X1 = "one table"`): named, never compared;
- a replaced decision: any mention is `E-MENTION-REPLACED` (naming the decision now in force).

A letter followed by a word is still an answer: `D2 a short clip` is checked like `D2 a`, and a mismatch is an error.
When the letter is a true English article, add an ignore directive. A value-like token that does not read is a warning
(`W-MENTION-PARSE`): a letter outside `[decisions] letters` after a separator (`D2 = f`), letters without a label for a
labelled decision (`L1 a`), a label for a choice decision (`D2 Q1 b`). The summary counts the mentions compared.

**Ignore directives** (the marker is `[decisions] ignore`). `plan-check: ignore D2: <reason>` (one or more known
decision or step ids, then a colon) skips only those ids on its line: their mentions, and step-id warnings; the other
checks still read the text before the marker, and forbidden-line patterns the whole line. The reason after the colon
is not read. Any other form, such as v0's `plan-check: ignore` or `plan-check: ignore: <reason>`, skips the whole
line. The summary counts every directive (`N suppressions`).

**Findings.** Every check reports a record `(code, severity, where, step, msg)`: `code` is `E-<AREA>-<WHAT>` for an
error and `W-<AREA>-<WHAT>` for a warning (the git checks use `V-<WHAT>`); `where` is a plan-relative file with
`:<line>` when known; `step` the step id or empty. The text line is `ERROR: <where>: <msg>` or
`warning: <where>: <msg>`; `--json` (PT-8) gives `{"code", "where", "step", "msg"}`. Codes so far:

| Area | Codes |
| --- | --- |
| configuration | `W-CONFIG-KEY` |
| loading | `E-TOML`, `E-DECISION-ID`, `E-DECISION-DUP`, `E-DONE-DUP`, `E-STAGE-DUP`, `E-RUN-DUP`, `E-FRONT-MATTER`, `E-STEP-ID`, `E-STEP-DUP`, `E-SECTION-DUP` |
| decisions and done entries | `E-DECISION-ALIAS`, `E-DECISION-FIELD` (also `aliases` and `decided_by`), `E-DECISION-STATUS`, `E-DECISION-SUPERSEDED-BY`, `E-DECISION-CHAIN`, `E-DONE-STATUS`, `E-DONE-TWICE` |
| stages and runs | `W-ORDER-MISSING`, `E-RUN-STAGE`, `E-RUN-STEP`, `E-RUN-TWICE`, `W-DONE-NO-RUN`, `E-RUN-MISMATCH`, `E-STAGE-MISMATCH`, `E-STAGE-FIELD` (a stage's `needs` or `gates` is not a list of strings) |
| step fields (the schema) | `E-STEP-ID-PATTERN`, `E-FIELD-MISSING`, `E-FIELD-TYPE`, `E-FIELD-ENUM`, `E-FIELD-REF`, `W-FIELD-UNKNOWN`, `E-KIND`, `E-STATUS`, `E-HOURS`, `E-DONE-NO-COMMIT`, `W-SCOPE-MISSING`, `E-DEP-UNKNOWN`, `E-DECISION-UNKNOWN`, `E-DECISION-REPLACED`, `E-DECISION-ALIAS` |
| externals.toml | `E-EXTERNAL-ID` (no id, or one with spaces), `E-EXTERNAL-DUP`, `E-EXTERNAL-FIELD` (title, kind, mode, since, met_on, note; or not an array of tables), `E-EXTERNAL-STATUS`, `W-EXTERNAL-KEY` |
| readiness and schedule | `E-DEP-DROPPED`, `E-DEP-ORDER`, `E-DEP-CYCLE`, `W-NEED-TEXT`, `W-GATE-TEXT`, `E-EXTERNAL-MODE`, `E-NEED-DROPPED` |
| texts | `E-MENTION-VALUE`, `E-MENTION-REPLACED`, `W-MENTION-PARSE`, `W-DECISION-UNNAMED`, `E-FORBID`, `E-SECTION-MENTION`, `W-STEP-MENTION`, `W-FILE-MISSING` |
| file scope (`may_change`) | `E-GLOB-SYNTAX`, `E-GLOB-SEGMENT`, `E-GLOB-BAREDIR` |

## Converting an old single-file plan: convert/notes.py

    python3 -I convert/notes.py [--plan DIR] notes OLD.md [--from-heading TEXT] [--out FILE]
    python3 -I convert/notes.py [--plan DIR] check [--stage S]

A one-time helper, moved out of `plan.py`: `notes` lists an old plan's add-on notes (`- From <somewhere>: ...`) into
`<plan folder>/notes.json` (owner patterns: `--step-id`, `--owner-line`, `--stage-heading`); `check` sees that every
note was merged into a step (its `merged_notes` field, `--field`) or dropped with a reason in a `dropped*.md` file
(`- <note id>: <reason>`), and prints `N notes; N errors` (exit 1 on errors). `--plan` defaults to the working
directory.

## Tests

    python3 -I -m unittest discover -s tests

Run from the repository root; `unittest` only; the suite stays under 60 s.

- `tests/plantest.py`: shared helpers. `PlanTestCase.fixture(name)` copies a fixture into a temporary folder,
  `plan(dir, ...)` runs `python -I plan.py --plan dir ...`, `call_plan(dir, ...)` makes the same call inside the
  test process (a fresh load each time; for bulk comparisons), `assertGolden(rel, text)` compares with
  `tests/golden/<rel>`; also readers for check, ready and who output and scratch git repositories.
- `test_config.py` (plan.toml, lookup, schema, display, the finding record), `test_mentions.py` (the decision
  register, the mention grammar, ignore directives, text fields), `test_blockers.py` (readiness, externals, gates,
  notes, the schedule checks, cycles, and `ready` against a brute-force definition on 200 seeded random plans),
  `test_globs.py` (the reading of `may_change` against `git ls-files ':(glob)…'` in a scratch repository and
  against `glob.translate` on 40,000 seeded cases when Python has it, companions, the lint of the entries, `who`),
  `test_python.py` (the version gate under
  the Command Line Tools' Python 3.9 when present, no API newer than 3.11, no project words in `plan.py`),
  `test_convert_notes.py`; the other modules hold the defect tests by area.
- `tests/golden/`: expected outputs. `PLAN_UPDATE_GOLDEN=1 python3 -I -m unittest discover -s tests` rewrites them;
  a commit that changes goldens lists them in its message.
- Known defects of the baseline are tests marked `@unittest.expectedFailure`, each naming the step that fixes it;
  that step removes the marker (an unexpected success fails the suite).
- `tests/local/` (git-ignored) holds a real project's data and the tests that assert its facts (below). Without it
  those tests do not exist and `tests/test_local.py` reports one skip. Nothing from a real project is committed.

`tests/fixtures/` holds synthetic plan folders in the baseline layout, each with the `plan.toml` v1 will read:

| Fixture | Holds | Shows (baseline) |
| --- | --- | --- |
| `two-step` | a valid plan: T-1 done in done.toml, T-2 open with a kind of its own and no Unity-style fields; a two-line plan.toml | 5 errors and 5 warnings on a valid plan (v1: 0 and 0) |
| `d1` | an open decision, an open external need, a free-text need | the blocked steps are listed as READY (v1: blocked, with typed reasons) |
| `d2` | wrong values after `=`, `:`, `( )`, `„ “`, `→`; "D8 a short clip"; "LC2 Q1 b" against "Q1 a, Q2 a" | only the plain form is checked |
| `d3` | an alias equal to another decision's id; an alias used twice | no error; brief prints another decision's value |
| `d4` | done with a sha that does not exist | accepted |
| `d5` | a dependency on a dropped step (and one on a dropped step that names its replacement) | no error (v1: `E-DEP-DROPPED`; the other waits for the replacement) |
| `d6` | dependencies in a later run and later in the same run; a done step | no error (v1: `E-DEP-ORDER` twice; the done step is exempt) |
| `d7` | `Assets/**/Foo.cs` and `**/Bar.cs` | they match `Assets/BarFoo.cs` and `Lib/FooBar.cs` (v1: no, as in git) |
| `d8` | a need, file globs and tests | dangling graph edges; `graph` writes into the plan |
| `d9` | two snapshots in one second | the second one crashes |
| `d10` | single-quoted strings in a step's front matter, then `done` | the step no longer parses |
| `minor-ids` | a mention of a step id that does not exist | not reported (v0 knew one fixed id style; v1 reports it) |
| `minor-look` | wrong values in `look`, `scenes` and `stop_rules` | only `stop_rules` is checked |
| `minor-notes` | a malformed notes.json | every command crashes (v1: only `convert/notes.py` reads it) |
| `gates` | three model approvals as gates (one open), a final package step whose stage lists two approval gates, a review whose dependency waits, a build step behind the same wait; invented content | (v1) the model step and the review are READY, with the open gate and the note listed; the package waits for its dependencies only |
| `globs` | `may_change` entries in every form check reports, six it accepts, and `[git] companions` | (v1) 12 errors: `E-GLOB-SEGMENT` 4, `E-GLOB-BAREDIR` 1, `E-GLOB-SYNTAX` 7 |
| `rich-sample` | five steps, eight decisions, one stage, project fields, a numbered-sections file, scanned files, a brief preamble; invented content | a valid plan (0 errors, 0 warnings) for goldens |

## Local data: tests/local/

    python3 -I tools/fill_local.py [SRC] [--dest DIR]

fills the git-ignored `tests/local/` from a source folder (default `handoff/src`, read only). SRC holds one
`<x>/plan/` folder (with `decisions.toml`), one `<x>/tools/plan.py` (the baseline tool, v0), one commit log (a `*.txt`
of `@@commit` records, as `git log --name-status` gives them; its `#` header says how it was made) and one folder of
run scripts named `<prefix>-run<N>.js`. `--plan-dir`, `--tool`, `--log` and `--scripts` name them instead; `--runs`
picks the run scripts by number (default `3,5,6,7`). It writes only these paths, and a second run gives identical
bytes; exit 0, or 2 when SRC is not as described (then it writes nothing):

| Path | Holds |
| --- | --- |
| `real-plan/` | the plan folder without `history.md`, `.history/`, `archive/`, `graph/`, `.git/` and `.DS_Store` (mirrored: stale files go) |
| `real-commits.txt` | the commit log, verbatim |
| `run-scripts/` | the picked run scripts, verbatim |
| `v0/plan.py` | the baseline tool, verbatim |
| `v0-golden/` | v0's output on `real-plan/` (mirrored): `index.json` lists each call's arguments, exit code, stderr and stdout file; the calls are `check`, `ready`, `ready --all`, `brief` of every step file, `run` of every run and `who` of every distinct `may_change` entry |
| `__init__.py` | written only when missing: it makes the folder a package, so `discover` runs its tests |

Written by hand and never touched by the tool: `real.plan.toml` (the real plan's configuration for v1; the local
tests pass it with `--config`, so `real-plan/` stays as the tool wrote it), `real-plan.expected` (the findings v1 must
report on `real-plan/`: lines starting with `#` are comments, every other line is one `ERROR:` or `warning:` line of
`check` exactly as printed, with its reason in the comment lines directly above it) and the local test modules
(`test_*.py`), which assert the real plan's facts. In `tests/plantest.py`: the paths
(`REAL_PLAN`, `REAL_COMMITS`, `RUN_SCRIPTS`, `V0_PY`, `V0_GOLDEN`, `REAL_TOML`, `REAL_EXPECTED`),
`requires_local(name, ...)` (skip unless those parts exist), `read_goldens()` and `load_module(path)`. v0 makes its
goldens in one process (`run_tool` in `fill_local.py`: the plan is loaded once for the read commands); they equal
separate command-line runs. Never run a writing command on `real-plan/`: use a temporary copy.
