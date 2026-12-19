# plantool

A plan checker and progress tool for agent-built projects: one Python file, `plan.py` (standard library only), plus
one `plan.toml` per project. It checks a plan of small step files against its decisions, file scopes, references and
schedule, says what is ready and why, and verifies "done" against git.

**Status:** version 1.0.0; CHANGELOG.md lists the changes. "The baseline" (v0) below means the earlier
single-project version this one grew from: `brief`, `ready`, `run` and `who` keep its text layout and only add lines.

## Concepts

- **Plan folder:** the files of one plan: `plan.toml` (the project's configuration), the step files, the decisions,
  the externals, the stages and runs, and `events.jsonl`, the tool's own log of state changes.
- **Step:** one small piece of work in `steps/<id>.md`, with a kind (such as `build` or `review`), a status (`open`,
  `in_progress`, `waits`, `done`, `dropped`), an estimate in hours, its dependencies, and `may_change`: the files its
  commit may change.
- **Stage and run:** a stage is a block of the project; a run is the list of steps one workflow builds in order, in a
  stage (`stages/*.toml`). After each run its commits are checked together (`verify --run N`, the gate).
- **Decision:** a question with an answer in `decisions.toml`; steps follow its value, and `check` compares each
  mention in the texts with it. An open decision blocks the steps that rely on it.
- **External:** something outside the plan (`externals.toml`): with mode `start` it blocks a step until it is met;
  with mode `gate` it is only shown (an approval the orchestrator collects).
- **Roles:** the orchestrator plans and launches a run and judges its gate; a build agent works on one step; a review
  agent (a review lens) reads a finished run. The tool only reads and records; it never starts an agent.
- **Trailer:** the line `Plan-Step: <step>` at the end of a commit message, which links the commit to its step.

## Run it

    python3 -I plan.py [--plan DIR] [--config FILE] [--json] [--quiet] <command> ...

Python 3.11 or newer (`tomllib`); nothing to install. `python3 -I plan.py --version` prints the version of the copy
(`plan.py 1.0.0`). A project starts with `init` and checks its setup with `doctor` (below: use in a new project).
Under an older Python, `plan.py` stops at once with exit 4 and `plan.py needs Python 3.11+, found 3.9.6` (the file
compiles under 3.9 so that this message can appear). The commands that read git (`log`, `verify`, `check --git`,
`done` with a commit sha, and `times` and `status` when a done step has no events or with `--source git`) need git
2.22 or newer on `PATH` (below: the git link), and so do `snapshot` and `diff` when `[history] vcs = "nested-git"`
(below: the plan history), and `doctor` checks it; the others never start git.

- **The plan folder:** `--plan DIR`, else `$PLAN_DIR`, else the nearest folder upwards from the working directory that
  holds a `plan.toml`, else `../plan` next to the folder that holds `plan.py` when that holds a `plan.toml` (a
  `tools/` + `plan/` layout); else exit 2.
- **The configuration:** `--config FILE`, else `$PLAN_CONFIG`, else `<plan folder>/plan.toml`; a plan folder without
  one is an error (exit 2). Flags win over the environment, the environment over the file, the file over defaults.

## Use in a new project

The tool is one file. A project keeps its own copy, so every agent and script of the project runs the same `plan.py`,
and nothing is installed.

1. **Copy `plan.py`** into the project, for instance as `tools/plan.py`, and commit it. `python3 -I tools/plan.py
   --version` names its version; its sha256 (`shasum -a 256 tools/plan.py`, or `sha256sum`) is the one CHANGELOG.md
   lists for that version (below: versions and releases).
2. **Make the plan folder**, from the project's top folder:

       python3 -I tools/plan.py init plan

   `init` writes `plan/plan.toml` (step ids `T-1`, `T-2`, ...; `rules.md` scanned; `[history] vcs = "none"`; `[tool]`
   pins the version and sha256 of the `plan.py` that ran it), `decisions.toml` and `externals.toml` (each with a
   commented example), `stages/order.toml` (one stage, `S1`, and run 1 without steps), an empty `steps/` and a
   `rules.md` stub for the plan's standing rules. It writes only into a folder that is new or empty (a folder that
   holds only `.DS_Store`, macOS Finder's file, counts as empty); anything else is refused with exit 3, and nothing is
   written. With `tools/plan.py` and `plan/` side by side, every command finds the plan folder by itself (`../plan`
   next to the folder that holds `plan.py`); elsewhere, pass `--plan plan`.
3. **Check the setup:** `python3 -I tools/plan.py doctor` (below) and `python3 -I tools/plan.py check`, which finds 0
   errors and 0 warnings in a new plan.
4. **Write the first step**, `plan/steps/T-1.md`, and list it in run 1 of `plan/stages/order.toml` (`steps =
   ["T-1"]`). Each field shown is required (below: a plan folder, step fields):

       +++
       id = "T-1"
       title = "Count the words of a file"
       stage = "S1"
       run = 1
       kind = "build"
       status = "open"
       commit = ""
       hours = [0.5, 1.0]
       depends_on = []
       needs = []
       decisions = []
       may_change = ["src/count.py", "tests/test_count.py"]
       tests = ["tests/test_count.py"]
       stop_rules = ["a file that is not UTF-8 text: stop and report"]
       +++
       # T-1 Count the words of a file

       Read the file named on the command line and count its words, split at white space.

   `check` validates it, `ready` lists it as `READY`, and `brief T-1` shows what an agent reads before it starts,
   with the size of that read in its last line (below: brief size).
   `examples/minimal/` is a complete small plan: two steps, one decision.
5. **Choose where the plan's history lives, before the first run.** `start` and `done` change the step files and
   `events.jsonl`. Recommended: add `plan/` to the project's `.gitignore` and give the plan a git repository of its
   own: set `[history] vcs = "nested-git"` and, under `[project]`, `repo = ".."` in `plan.toml`, then run `snapshot
   --init-repo start` (below: the plan history). The project repository may also track the plan folder: its files
   are the plan's own, so the git checks never flag them (below: the plan folder in the project repository); with
   `vcs = "none"` add `plan/.history/` to `.gitignore` then, so the folder copies of `snapshot` stay out. `doctor`
   checks the project repository, the plan history and the `.gitignore` entry. Commit this set-up before the run's
   first step commit: a commit that names no step and changes a file outside the plan folder (such as
   `.gitignore`), made after a run's first step commit, belongs to that run and fails its gate (`V-ORPHAN`); give
   such a commit a step's trailer, or make it before the run.
6. **The first run:** `start T-1`; do the work; commit it with the trailer that names the step (`git commit -m "Count
   the words" --trailer "Plan-Step: T-1"`; `--trailer` needs git 2.32 or newer: with an older git, end the message
   with the paragraph `Plan-Step: T-1`); `done T-1 <sha>`, which checks the commit first (below: the git checks);
   after the run, `verify --run 1` (the gate), `times` and `status`. A commit that changes a file outside the step's
   `may_change` is still closed by `done`, with a warning in the step's change-log line; `verify --run 1` reports it
   as an error, for the orchestrator to judge.
7. **Tell the agents:** put the block that `agents-md` prints into the project's `AGENTS.md` (or `CLAUDE.md`), and
   copy and link the skill (below: agent instructions).

### A run, day to day

- **Orchestrator, before a run:** `status` (what blocks the next run, the open questions), `ready --run N --json`
  (the run's steps for the workflow's arguments) and `check --strict` (the launch gate; `--scan <script>` adds the
  run script).
- **Build agent, per step:** `brief <step>`, `start <step>`, the work, `tests-for <changed paths>`, a commit with the
  trailer, `done <step> <sha>` (it reports its warnings), `check`.
- **Review agent:** `brief <review step>`, `verify --run N --json`, and with a `nested-git` history `diff --run N
  --stat`.
- **Orchestrator, after a run:** `verify --run N --record` (the gate; it judges each finding), `times --run N` and
  `status`.

`examples/unity-like.plan.toml` is a fuller configuration, for a Unity-like project with invented names: step kinds,
project fields shown in the brief, `.meta` companions, the protected `ProjectSettings/**` and `Packages/**`, and the
plan history.

### doctor

`doctor` checks the environment and the plan's setup, one line per check: `ok`, `warning`, `problem`, or `skipped`
(it needs what an earlier check found missing, and the line says what), then the check's name and what it found,
and for a warning or a problem what to do; then a summary, `doctor: N ok, N warnings, N problems, N skipped`. The
checks, in this order:

- `python`: the version and the path of the Python that runs `plan.py` (3.11 or newer).
- `git`: found on `PATH`, and 2.22 or newer; else a problem (the git link and a `nested-git` plan history need it).
- `plan folder`: the folder the lookup found, and how (`--plan`, `PLAN_DIR`, upwards from the working folder, or
  `../plan` next to `plan.py`); none is a problem.
- `plan.toml`: the configuration loads; else a problem, with the line every other command would stop with. Unknown
  keys are a warning.
- `plan files`: the plan's files load (a malformed one is a problem); `check` validates what they say.
- `plan.py version` and `plan.py sha256`: the running `plan.py` against `[tool] version` and `sha256` in `plan.toml`.
  Nothing pinned is a warning; another version, or another sha256 (local edits or another version), is a problem.
  Each line says how to pin the running copy.
- `project repository`: the repository the git link reads, with its path, how it was found (`[project] repo`, or the
  repository that holds the plan folder) and the integration branch's tip. None, a folder inside a repository, a
  shallow clone or an unknown branch is a problem; a detached HEAD without `[project] branch` is a warning.
- `plan history`: with `vcs = "none"`, none of its own (folder copies in `.history/`); with `nested-git`, the plan
  folder's own `.git` and its snapshots, or a problem: no `.git` (`snapshot --init-repo <label>` starts it), a `.git`
  that is a link or a file, or a repository that tracks files that are not the plan's (a project repository whose
  top folder is the plan folder). No snapshot yet is a warning.
- `plan folder ignored`: with `nested-git`, whether the project repository keeps out of the plan folder: a warning
  when it does not ignore it (its `git status` then lists the plan history as an embedded repository) or tracks files
  of it (`git rm -r --cached <plan folder>` there); fine when the plan folder lies outside it. With `vcs = "none"`
  there is nothing to check: the plan's files may be part of the project's (below: the plan folder in the project
  repository).

`doctor` reads only, and runs git through the same layer as the git link. What it finds missing, git or a
repository among them, is its finding: exit 1 when a check found a problem, else 0 (warnings or not), never 4 for
what it diagnoses. With `--json` each warning and problem is also a finding of the envelope (`W-DOCTOR-...`,
`E-DOCTOR-...`).

### Agent instructions

Agents learn the tool from two short texts: a block in the project's `AGENTS.md` or `CLAUDE.md`, which every agent
reads at the start, and a skill, which an agent loads when its work needs it.

- **The block.** `python3 -I tools/plan.py agents-md` prints at most 10 lines of Markdown, ready to paste: read the
  brief first, the commands an agent may run, a step's status changes only through the tool, the commit trailer
  (`[git] trailer`, default `Plan-Step`) and `check` must pass. It never writes a file: paste the block yourself, or
  append it with `python3 -I tools/plan.py agents-md >> AGENTS.md`. Run it in the folder the agents work in (usually
  the project's top folder) with the project's copy of `plan.py`: its commands then name that copy and the plan
  folder relative to that folder, without `--plan` when the tool finds the plan folder from there by itself, and
  without `--config` when the configuration is the plan folder's `plan.toml`. A path outside that folder cannot be
  named for the agents: the block then holds a placeholder, `<path to plan.py>`, `<plan folder>` or `<plan.toml>`, to
  replace by hand, and `agents-md` warns (`W-AGENTS-PATH`: on stderr, with `--json` in the envelope). Exit 0.
- **`AGENTS.md` or `CLAUDE.md`.** Many agent tools read `AGENTS.md`. Claude Code reads `CLAUDE.md`, and `AGENTS.md`
  only when the project has no `CLAUDE.md`. So put the block into `AGENTS.md`; a project that has a `CLAUDE.md` adds
  the line `@AGENTS.md` to it, which imports `AGENTS.md` there (or puts the block into `CLAUDE.md` instead).
- **The skill.** `skill/SKILL.md` is the longer form: the build agent's steps (brief, start, tests-for, the commit
  with the trailer, done, check), what a review agent reads, and the exit codes. Its front matter holds three keys,
  all of the portable kind (outside Claude Code a skill may hold only `name`, `description`, `license`,
  `compatibility`, `metadata` and `allowed-tools`; any other key is an error there): `name` (`plan`), `description`
  (what it is for and when to use it) and `allowed-tools` (running the tool: `Bash(python3 -I tools/plan.py:*)`).
  Copy the folder next to the project's copy of `plan.py`, then link it where the agent tools look for skills:
  Claude Code in `.claude/skills/`, others (Codex, for one) in `.agents/skills/`. From the project's top folder, with
  `<plantool>` the folder of this repository:

      cp -R <plantool>/skill tools/skill
      mkdir -p .claude/skills .agents/skills
      ln -s ../../tools/skill .claude/skills/plan
      ln -s ../../tools/skill .agents/skills/plan

  The links are relative, so they hold in every clone; commit them with the folder. A link's name is the skill's
  name, `plan`. If the project keeps `plan.py` somewhere else than `tools/plan.py`, change the path in
  `allowed-tools` and in the text. Where links are no option, copy the folder to both places instead.

## Versions and releases

- **The version** is one constant in `plan.py` (`major.minor.patch`); `python3 -I plan.py --version` prints it.
- **CHANGELOG.md** lists each version, newest first: `## <version> (<date>)`, what changed, and the line `plan.py
  sha256: <64 hex digits>`, the sha256 of that version's `plan.py`. An entry marked `(unreleased)` is still being
  built: its release sets the date and the final sha256, and tags the repository `v<version>`. A test holds the top
  entry to the version in `plan.py` and, once it is released, to `plan.py`'s sha256, so a change to `plan.py` after a
  release needs a new entry.
- **A project pins its copy** in `plan.toml`, `[tool] version` and `sha256`, which `init` writes for the `plan.py`
  that ran it. `doctor` compares the running copy with them: another sha256 means local edits or another version.
- **To update a project's copy:** replace its `plan.py` with the release's, compare the sha256 with CHANGELOG.md, set
  `[tool] version` and `sha256` to the new values (`doctor` prints them), then run `doctor` and `check`.

## A plan folder

| File | Holds |
| --- | --- |
| `plan.toml` | the project's configuration (below); the minimal one is two lines |
| `decisions.toml` | `[[decision]]`: `id`, `value`, `status` (names from `[decisions] status`), `meaning`, `date`; optional `aliases` (other names of the decision), `superseded_by` (required for a replaced status), `decided_by`; an open question has `status = "open"` and its options as the value, such as `value = "a, b or c"`; the register's rules are below |
| `externals.toml` | optional: `[[external]]` entries for what the plan waits for outside itself (below) |
| `steps/<id>.md` | one step: TOML front matter between `+++` lines (core and project fields, below), then its text. Lines may end in `\n` or `\r\n` (a Windows checkout) and a file may start with a byte order mark; `done` keeps a file's line ends |
| `stages/*.toml` | `[[stage]]` tables (`id`, `title`; optional `needs` and `gates`, external ids that count for every step of the stage) and `[[run]]` tables (`id`, an integer, `stage`, `title`; `steps`, the run's step ids in order; optional `review` lenses and a `look` note); `order = [...]` orders the stages. A table without an id of its type, or a field of another type, is an error (`E-STAGE-FIELD`) and is left out (of a list of step ids, the ids stay) |
| `done.toml` | `[[step]]` entries for steps finished before the plan folder existed (the name is `[files] done`): `id`, `title`, `stage`, `run`, `status`, `commit`, `summary`, and optionally `kind` and `hours`, which count for `times` as a step file's do; `check` validates `kind` (one of `[steps] kinds`), `hours` (`[low, high]`) and `commit`, and warns about a key that is none of these and no step field |
| `events.jsonl` | the tool's own log of state changes, written by `start`, `done`, `wait`, `resume` and `verify --record` only (below: events) |
| `.git`, `.gitignore` | with `[history] vcs = "nested-git"`: the plan history, a git repository of the plan's own (below: the plan history) |
| `.history/` | with `[history] vcs = "none"`: the snapshots, as folder copies |
| the files of `[files] scan` and `[[sections]]` | text that `check` scans; numbered sections that steps name |

**Step fields.** Core: `id`, `title`, `stage`, `run` (int), `kind`, `status` (`open`, `in_progress`, `waits`, `done`,
`dropped`: fixed), `commit`, `hours` (`[low, high]`), `depends_on` (step ids), `needs` (external ids in mode start),
`decisions` (decision ids), `may_change`, `tests`, `stop_rules`, all required; optional `gates` (external ids in mode
gate), `replaced_by` (a dropped step's successor, a step id), `wait` (a table: `on`, the decision or external the step
waits on; `note`, the resume note; `was`, the status `resume` sets back, which `wait` writes). Project fields come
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
| `[steps] close_without_commit` | list of kinds, `[]` | kinds that may close without a commit: `done <step> none` for any other kind is refused (`E-DONE-NONE`) unless `--force` |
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
| `[brief] also_read` | list of paths, `["rules.md"]` | the files every agent reads besides its brief, relative to the plan folder (a path may leave it, such as `"../AGENTS.md"`): `brief` adds their size to the brief's (below: brief size). The default counts `rules.md` only when the plan folder holds one; a file you list that is not there is a warning (`W-BRIEF-READ`) and counts nothing; `[]` counts the brief alone. An empty path is a configuration error (exit 2) |
| `[brief] max_tokens` | integer, `0` | the most tokens a brief and the `also_read` files may come to before `brief` warns (`W-BRIEF-SIZE`); `0`: no limit. Tokens are estimated as bytes / 4 (below: brief size). A negative number is a configuration error (exit 2) |
| `[project] name`, `repo`, `branch` | strings, `""` | the name (graph title); the project repository's top folder, relative to the plan folder (an absolute path works too; `who` takes paths under it; empty: the repository that holds the plan folder, which a plan folder with a `.git` of its own may not use, below); the integration branch (a branch name, or any revision; empty: `HEAD`, the current branch). A branch with spaces or a leading `-` is a configuration error |
| `[git] companions` | list, `[]` | files that go with a covered file or folder, such as `["{path}.meta", "{dir}.meta"]` for Unity's `.meta` files (below); a template holds `{path}` or `{dir}` once, with plain text around it (else exit 2) |
| `[git] trailer` | string, `"Plan-Step"` | the commit trailer that names a step (`Plan-Step: T-3`; letters, digits and `-`, else exit 2) |
| `[git] protected` | list of `may_change`-style globs, `[]` | paths the scope check always reports (`V-SCOPE`), even when a `may_change` entry covers them, such as `["ProjectSettings/**", "Packages/**"]` |
| `[git] run_commits` | `"branch"` | where the commits of a run (`log --run N`, `verify --run N`) begin and end (below: the commits of a run): `branch`, every commit after the plan's first belongs to a run, the newest run's up to the branch's tip; `steps`, each run from its first step commit to its last, for a branch that several plans or other work share. Any other value is a configuration error (exit 2) |
| `[history] vcs` | `"none"` | the plan history (below): `nested-git`, a git repository of the plan's own in the plan folder, or `none`, folder copies in `.history/`; any other value (`project-git` is not built) is a configuration error (exit 2) |
| `[history] track` | list of `may_change`-style globs, `[]` | with `nested-git`: more plan files a snapshot commits besides the ones the tool reads, such as `["*.md", "notes.json", "checklists/**"]` (relative to the plan folder) |
| `[tool] version`, `sha256` | strings, `""` | the `plan.py` this plan is checked with: its version and the sha256 of the file (64 hex digits); `init` writes both, `doctor` compares the running `plan.py` with them (above: versions and releases) |

## Commands

| Command | Does |
| --- | --- |
| `check [--stage S] [--scan FILE ...] [--strict] [--git]` | validates everything; prints `warning:` and `ERROR:` lines, then a summary line (`N step files, N done entries, N decisions, N runs[, N <section name>s]; N errors, N warnings; N mentions checked, N suppressions`). Exit 1 on an error; with `--strict` on any finding, warnings included (the launch gate). `--stage S` checks the steps of stage S; a stage the plan does not have is a usage error (exit 2), so a typo never passes the gate. `--git` also compares the steps' statuses with the integration branch (below: the git checks): a done step whose recorded commit names no commit (`V-SHA`, an error) or one the branch does not reach (`V-ANCESTOR`, an error); a step that is open, in progress or waits while commits on the branch carry its trailer (`V-ORPHAN`, a warning). Without `--git`, `check` never starts git |
| `ready [--all] [--run N]` | the open steps without a blocker (`READY`), in plan order; `--all` adds the blocked ones; `--run N` keeps the steps run N lists. The step line keeps the baseline's layout (`waits for:` names the dependencies that block, `needs:` the raw needs); indented lines below it name the other blockers (`blocked by:`), the notes and the gates, each a list joined by `; `. Exit 0, also when nothing is ready (`nothing ready`) |
| `brief <step> [--raw]` | what a build agent reads: first, before the baseline's layout, the resume note, as one line and a blank line: for a step that waits, `Waits on Q1 (decision, open): <note>` (what it waits on, its kind and status as the plan holds it; `(no decision or external of that name)` when its `wait.on` names none); for a step that is open or in progress again after `resume`, while its round of work is open (no `done` event since), `Resumed <date> <time> after a wait on Q1: <note>` (the resume event in `events.jsonl`, which keeps the wait's note, so an agent restarted on the step reads it); then the step; for a step that is not done or dropped one line per blocker (`Blocked by: ...`), note (`Note: ...`) and gate (`Gate: ...`, with the external's title); its dependencies, its decisions' binding values, its sections, its project fields as `[fields]` says, and its text. In the step's texts (its text, its stop rules and the fields `[fields]` marks `text = true`) each decision reference such as `{D2}` shows the decision instead, `D2 = b+c (binding, 2026-12-10)` (below: decision references); `--raw` prints them as written. Last, after a blank line, the size of what an agent reads: `Brief size: 3210 bytes (≈ 803 tokens); also read: rules.md 20480 bytes (≈ 5120 tokens); total 23690 bytes (≈ 5923 tokens)`, with `; limit N tokens` when `[brief] max_tokens` sets one, and the warning `W-BRIEF-SIZE` on stderr above it (below: brief size); `--quiet` leaves the line out. A step that names an ambiguous alias gets no brief (exit 1, the error on stderr); a step without a step file is a usage error (exit 2) |
| `start <step> [--force REASON] [--by WHO]` | starts a step: `status = "in_progress"` in its front matter (a verified edit, below), then a `start` event in `events.jsonl`. A step in progress already changes nothing (exit 0). Refused, with nothing written (exit 3, the reasons on stderr): a step that is done, dropped or waits (`E-START-STATUS`), and an open step with a blocker, one `E-START-BLOCKED` per blocker as `ready` and `brief` find them, its kind in brackets (`T-9 is blocked (waits): dependency T-6 waits (on glass)`: a waiting dependency means wait, not fail). `--force REASON` starts it anyway: a `force` event (the reason and the refusals) comes before the `start` event. `--by WHO` fills the events' `by`. A step without a step file, an empty reason or a bad `PLAN_TEST_NOW` exits 2. No git |
| `wait <step> --on ID [--note TEXT] [--by WHO]` | sets a step that is open or in progress to wait on a decision (its id or an alias; the id is written) or an external: `status = "waits"` and `wait = { on = "<id>", note = "<note>", was = "<the status it had>" }` in its front matter (a verified edit, below), then a `wait` event (its note: `on <id>: <note>`). The same wait again (the same `on` and note) changes nothing (exit 0). Refused, with nothing written (exit 3, on stderr): a step that waits already on something else or with another note (resume it first), and a step that is done, dropped or of another status (`E-WAIT-STATUS`). An `--on` that names no decision or external, or an ambiguous alias, and a step without a step file exit 2. A name that is both a decision and an external is the decision, as `status` counts it. `brief` prints the note first (above). No git |
| `resume <step> [--by WHO]` | ends a step's wait: the `wait` table out of its front matter and `status` back to the table's `was` (`open` or `in_progress`; `open` when the table names neither, such as a wait set by hand), in one verified edit, then a `resume` event with the wait's note (`on <id>: <note>`), which `brief` prints first while the step's round of work is open. It says when the decision is still open or the external not met, and resumes the step anyway. A step that is open or in progress changes nothing (exit 0); one that is done, dropped or of another status is refused (exit 3, `E-RESUME-STATUS`); a step without a step file exits 2. No git |
| `done <step> <sha> [--note TEXT] [--force REASON] [--by WHO]` | marks a step done at a commit (7 to 64 lower-case hex digits) or `none`. The same commit again (or a sha that abbreviates it) changes nothing (exit 0, no git call). Else it runs the checks first (below: the git checks; `none` needs no repository). Refused, with nothing written (exit 3, the findings on stderr, each git check with its code): a step done at another commit (`E-DONE-CONFLICT`), a dropped one (`E-DONE-DROPPED`), `none` for a kind that `[steps] close_without_commit` does not list (`E-DONE-NONE`), a commit that does not exist (`V-SHA`) or that the integration branch does not reach (`V-ANCESTOR`), a dependency that is not done or whose commit is no ancestor of this one (`V-DEPS`). Recorded, never refused (warnings, on stderr): files outside the step's `may_change` and protected paths (`V-SCOPE`), a commit without the step's trailer (`V-TRAILER`), a waiting dependency of a kind in `[steps] proceed_past_waits` (`V-DEPS`), and uncommitted changes under its `may_change` (`V-LEFTOVER`, on stderr only). Then, in one write each: `status` and `commit` in its front matter (a verified edit, below) and the line `- <date>: done at <sha> (<note>) [warnings: <code> <msg>; ...]` as the last line of its `## Change log` section (before the blank lines and the next heading of level 1 or 2; the section is added at the end of the file when there is none); then a `done` event in `events.jsonl` (its note: the note and the recorded warnings). `--force REASON` records a refused step anyway: the line gets `[forced: <reason>; <the refusals>]` and a `force` event (the reason and the refusals) comes before the `done` event. `--by WHO` fills the events' `by`. An unknown step or a bad sha exits 2; git missing or no repository (with a sha) exits 4 |
| `verify <step> [--sha SHA] \| --run N \| --range A..B [--record] [--by WHO]` | the git checks (below) as the gate after a run: of a step's commit (its recorded commit, or `--sha`: the commit checked as that step's, as `done` would), of the commits of run N (below: the commits of a run; the run's steps checked too), or of the commits B reaches and A does not. Each commit as `log` lists it (a commit whose steps record no `may_change` adds `(scope not recorded)`), its findings below it, then the steps' findings, then a summary line: `verify <target>: N commits: N scope checked, N scope not recorded, N naming no step; N errors, N warnings` (`1 error`, `1 warning` in the singular; `, N plan only` after `naming no step` when commits change only the plan's own files: below, the plan folder in the project repository). Every finding is an error except `V-LEFTOVER` (not for `--range`: a range is history) and a waiting dependency of a kind that proceeds past waits. Exit 0, or 1 on an error. A pure read; `--record` adds one `verify` event (its note: the summary without `verify `; its sha: the step's or the last commit's) and nothing else. No step, `--run` and `--range` together, an unknown step or run, a range that is not `A..B` or names no commit: exit 2 |
| `who <path>` | the steps whose `may_change` matches a path as git reads the entries (below), each with the first entry that matches; companions do not count here. The path is relative to the repository (a leading `./` is dropped, as `find` prints paths); an absolute path under `[project] repo` works too |
| `tests-for <path> ... [--all]` | the tests to run after changing these paths: the union of the `tests` of every step whose `may_change` covers one of the paths, read as `who` reads it, and whose work exists or is under way (status `done`, `in_progress` or `waits`: a done step's tests guard what it built), with the steps; `--all` takes every step, also the open and dropped ones, whose tests mostly do not exist yet (a later review's full test pass among them). A companion of `[git] companions` counts for the file or folder it goes with, as in the scope check, so `Assets/Lamp.cs.meta` brings the tests of the steps that cover `Assets/Lamp.cs` (`who` lists no step for it). Text: `tests:` with one line per test (natural order) and the steps that list it (plan order), or `tests: none`; `steps:` with one line per step (plan order: id, status, run, then each path it covers `via` the entry, `(companion {path}.meta)` when a companion, `(no tests)` when it lists none); `left out (open or dropped; --all adds them): ...` for the steps that cover a path but were not taken; `no step lists: ...` for the paths no step covers (they add nothing). Paths as for `who`. Exit 0 |
| `affects <id>` | what uses an id: a decision (the steps that name it or mention it in any text field; an alias works too), an external (the steps whose `needs` or `gates`, or their stage's, name it), a numbered section (`<prefix><n>`: the steps whose fields refer to it) or a step (the steps that depend on it). An unknown id, or a section number the section file does not have, exits 1 (`E-ID-UNKNOWN` on stderr) |
| `deps <step>` | the steps it depends on, directly or not (upstream), and the steps that depend on it (downstream). An unknown step exits 1 |
| `run <n>` | the run's steps in its order with status, kind, hours, title and the `run = true` fields; below each step that is not done or dropped its blockers (all of them), notes and gates; the hours, review lenses and look note. An unknown run is a usage error (exit 2) |
| `graph [--mermaid] [--out DIR]` | the typed graph, derived on every call and never stored (below): each node with the edges that start at it, then the counts; `--mermaid`: one Mermaid flowchart per stage; `--out DIR` writes `DIR/graph.json` (what `--json` prints) and `DIR/graph.md` (what `--mermaid` prints) instead and says so. Without `--out` it writes nothing |
| `log [--run N \| --range A..B]` | commits of the project repository, parents before children, one line each: the short sha, the commit date, its steps and its subject, then a summary line (`N commits: N with a trailer, N by a recorded commit, N naming no step`, and `, N plan only` when commits name no step and change only the plan's own files, which are labelled `plan only`). A commit's steps are its trailer's values (`[git] trailer`; a trailer may list several ids, separated by commas; an id the plan does not have says `(not in the plan)`), else the steps that record it as their commit (the step file's `commit`, else the done file's; an abbreviation names the commit it starts; marked `(recorded)`), else `no step`. `--run N`: the commits of run N (below); `--range A..B`: what B reaches and A does not, as `git log A..B` (two revisions, each a sha, a branch, `HEAD~2`, ...); neither: the plan's commits, from the earliest commit a step names to the integration branch's tip. A run the plan does not have, a range that is not `A..B` or names no commit, an unknown branch: exit 2; git or the repository missing, or a git call failing: exit 4. Reads only |
| `times [--run N] [--by-kind] [--remaining] [--source events\|git]` | actual times against the estimates (below: actual times). Without `--by-kind` and `--remaining`: a line naming the source, then each run's done steps (plan order), one line each: id, kind, the actual minutes, the estimate (`hours`), the ratio and where the time comes from (`events`, `git (includes waiting)`, `git (includes the wait before the run; not in the reference or the span)`, or `no time: <why>`; what a time leaves out in brackets); the run's span (`span N min, <start> → <end>`, `(includes waiting)` when a step's time comes from git); then the gaps between runs (`gap run 1 → run 2: N min`, `unknown (...)` when the later run's start comes from git, `overlaps by N min`) and a summary line (`N done steps: N with a time (N by events, N by git), N without; N with a ratio, N without an estimate`). `--by-kind`: per kind (the `[steps] kinds` order, then the others; `no kind` last) the number of steps with a ratio, the median ratio and its range, or `no reference`. `--remaining`: per run with an open step (open, in progress or waits) and in total, the open steps, their estimated hours and the remaining hours with their range, the steps whose kind has no reference and the steps without an estimate. `--run N`: only run N's steps, span, open steps and the kinds of its done steps (no gaps; the remaining time still uses every done step's ratio, and its heading says so; without `--run` the kinds of the open steps are listed too). `--source events` or `git`: only that source; default: events, else git. An unknown run or source exits 2; git missing when a step needs it exits 4. Reads only |
| `status [--run N] [--source events\|git]` | what the orchestrator reads before a run (below: status and the decision queue): a line `status on <today>; actual times by <source>`; one line per run (`run N  <stage>  N done[, N dropped][, N open (N in progress, N waits)]  <estimate>`, then the actual time of its done steps against their estimates, `actual N min against N h: ratio N` (`(includes waiting)` when a time comes from git; a step whose git time includes the wait between runs is left out), and for a run with open steps `remaining N h (low-high h)`, naming the steps without a reference or estimate); the next run, `next run N (<stage>): <title>` (`--run N`: `run N ...`, that run instead), with its ready steps (`ready: ...` or `none`), its steps in progress since their start event, and one line per thing that holds its steps back, each followed by those steps: `decision D, open since <date> (N days)` (`dated N days ahead` for a date after today), `external X (<status>)`, `prerequisite „<need>“ (no status)`, `T-9 waits (on <id>: <note>)`, `dependency T-4 (run N) is <status>`, then `gate X (<status>)`; or `next run: none` when no run has a step that is open, in progress or waits; when the next run has no step ready or in progress, the same for the first run after it with a step that is open, in progress or waits, as `then run N (<stage>): <title>` (not with `--run N`); the open decisions (below); `last recorded verify: <time>  <its summary> (by <who>)` or `none`; `remaining (all runs): ...` as `times --remaining` totals it. `--source` as for `times`. An unknown run exits 2. Reads only |
| `decisions [--open]` | the decision register: a count by what the statuses mean, then one line per decision in natural id order (id, status, who decided, date, value; `(replaced by D4)`, `(aliases W1)`); then the question queue, `open decisions, oldest first:`, one line per open decision (`D7  since <date> (N days)  blocks T-3, T-5` or `blocks no step`; `no date` when its date does not read, `dated N days ahead` for a date after today), its `topic` below it. `--open`: only the queue. Reads only |
| `snapshot <label> [--init-repo]` | with `[history] vcs = "nested-git"` (below: the plan history): stages the plan's files by explicit path and commits them into the plan's own repository, the label as the message, at the tool's clock; prints `snapshot <label>: <sha>, N files`, or `snapshot <label>: nothing changed since <sha>; no commit` (exit 0, no commit). `--init-repo` first runs `git init` in the plan folder and adds `.history/` and `.DS_Store` to its `.gitignore` (refused, exit 3, when the plan folder has a `.git` already). A plan folder without a `.git` of its own, or whose `.git` is a link or a file, exits 4 before any git call; so does one whose repository tracks files that are not the plan's (a project repository whose top is the plan folder), before anything is written, and `[project] repo` naming the plan folder exits 2; a commit git cannot make exits 4 (one line; for a missing identity: `git has no identity for the commit`, set `user.name` and `user.email`). With `vcs = "none"`: copies the plan folder (without `.history/`, `graph/`, `archive/`, `.git`) to `.history/<date>-<time>-<label>`, or with `-2`, `-3` ... added when that name is taken; prints the copy's path. The copy is made under a hidden temporary name and then renamed, so no snapshot replaces another and a crash leaves no half copy under a snapshot's name; a link is copied as a link (never followed out of the plan folder), and a `.history` that is a link or leads out of the plan folder is refused (exit 3). An empty label exits 2 |
| `diff [A] [B] [--stat \| --full]`, `diff --run N [--stat \| --full]` | what changed in the plan history (`vcs = "nested-git"`; else exit 2): `diff` the last snapshot against the files now, `diff A` snapshot A against the files now, `diff A B` A against B (a snapshot's sha, `HEAD~2`, ...; the files now as git sees the files the history tracks: take a snapshot to include new files); `--run N`: the run's span from `events.jsonl` (the first `start` event of its steps, else the first `done` event, to the last `done` event; open while there is none), the snapshots taken inside it, and the change from the last snapshot at or before its start (none: the first one inside it) to the first snapshot at or after its end (none, or no end: the last snapshot). Text: the span and the snapshots (`--run`), `from <sha> <time> <label>` and `to ...`, one line per changed step (`T-3  M steps/T-3.md`; steps in plan order), `other files: M done.toml, ...`, a summary line `N steps changed, N other files` (`1 step`, `1 other file` in the singular); `--full` adds the whole diff (`git diff`, without external diff tools or text conversion). `--stat` is the default. Against the files now, git works on a copy of the plan repository's index (below), so nothing in the plan folder changes. A run whose steps have no event, or with no snapshot before or during it, says so (exit 0). An unknown run, a revision that names no snapshot, a history without a snapshot, or revisions with `--run`: exit 2. Reads only |
| `init [DIR]` | a new plan folder: DIR, else the `--plan` folder, else `./plan`, created when missing (with its parents), with `plan.toml`, `decisions.toml`, `externals.toml`, `stages/order.toml`, an empty `steps/` and `rules.md` (above: use in a new project), each file written atomically and `plan.toml` last; then a line naming them and a line saying what to do next. A folder that holds anything but `.DS_Store`, or a path that is a file, is refused (exit 3) and nothing is written. No git |
| `doctor` | the environment and the plan's setup, one line per check, then a summary (above: doctor); exit 1 when a check found a problem, else 0. Reads only |
| `agents-md` | prints the block for the project's `AGENTS.md` or `CLAUDE.md` (above: agent instructions): at most 10 lines of Markdown that tell an agent to read the brief first, which commands it may run, that a step's status changes only through the tool, the commit trailer (`[git] trailer`) and that `check` must pass. Its commands name this `plan.py` and the plan folder relative to the working folder, with `--plan` and `--config` only when the tool would not find them from there; a path outside the working folder is a placeholder (the warning `W-AGENTS-PATH`, on stderr). Writes nothing; exit 0 |

**Exit codes:** 0 ok (also `ready` with nothing ready); 1 findings (`check` found an error, or with `--strict` any
finding; `brief` or `affects` met an ambiguous alias; `affects` or `deps` of an unknown id; `doctor` found a
problem); 2 usage or configuration
error (argparse's errors among them; `brief`, `start`, `wait` or `resume` of a step without a step file, a `wait --on`
that names no decision or external, `run`, `ready --run`, `times --run`, `status --run` or `diff --run` of an unknown
run; `diff` without `vcs = "nested-git"`, or of a revision that names no snapshot; `snapshot --init-repo` without `vcs =
"nested-git"`; `--json` on a command that changes state; `check --stage` of a stage the plan does not have; a `--plan`
or `PLAN_DIR` folder that does not exist; `log`'s usage errors and a plan folder with its own `.git` but no `[project]
repo`, or with `nested-git` a `[project] repo` that names the plan folder), and a malformed file (below); 3 refused
state change (`start`, `done`, `wait` or `resume` refused, or a front-matter edit that would change more than it should;
`snapshot --init-repo` in a plan folder with a `.git`; a `.history` that is a link; `init` of a folder that is not
empty, or of a file); 4 environment (Python below 3.11; a
write that fails, such as a full disk or a folder without write permission; git not on `PATH`, no repository where
`[project] repo` points or around the plan folder, a shallow clone, a repository without a commit, a git call that fails
or runs longer than 30 s; with `nested-git`, a plan folder without a `.git` folder of its own, one whose repository
tracks files that are not the plan's, or a snapshot commit git cannot make), and a defect of plan.py itself: an
exception no command expects prints one line, `plan.py: internal error: <type>: <message> (plan.py line N, in
<function>); please report it`, and never exits 1, which means findings. `done` exits 3 when it refuses and 4 when it
needs git (a commit sha) and git or the repository is missing; `verify` exits 1 on an error finding; `doctor` reports
git or a repository missing as its finding (exit 1), never with exit 4. A plan file of the
wrong shape (valid TOML, a value of another type) is `check`'s finding; the other commands answer with what they can
read and show such a value as it is.

**Global options**, before the command or after it: `--json` (below) and `--quiet`, which leaves out the lines that
only sum up or confirm (`check`'s, `times`' and `diff`'s summary line, `start`'s, `wait`'s, `resume`'s, `done`'s,
`snapshot`'s (with `nested-git`), `graph --out`'s and `init`'s confirmation, `doctor`'s summary line and `brief`'s size line);
results and findings stay, and it changes nothing in JSON.

## Output: text, JSON and the order rule

Results go to stdout, diagnostics to stderr: the configuration's warnings (except in `check`, which lists them with
its findings), a refused or failed command's messages. `brief`, `ready`, `run` and `who` keep the baseline's (v0's)
text layout and only add lines.

**`--json`** on `check`, `ready`, `brief`, `run`, `who`, `tests-for`, `deps`, `affects`, `graph`, `log`, `verify`,
`times`, `status`, `decisions`, `diff`, `doctor` and `agents-md` prints one JSON document whenever the command exits 0
or 1:

    {"schema": "plan/1", "command": "ready", "ok": true, "errors": [], "warnings": [], "data": {...}}

The keys come in this order; `ok` is true exactly when the exit code is 0; `errors` and `warnings` hold the command's
findings as `{"code", "where", "step", "msg"}` (for every command but `check`, `verify` and `doctor` that is the
configuration's warnings, `agents-md`'s `W-AGENTS-PATH`, `brief`'s `W-BRIEF-SIZE` and `W-BRIEF-READ`, and the errors that made it exit 1, with `data` null then); a
git check's `V-` code may stand in either list, since the command sets its severity. On exit 2, 3 or 4 stdout stays
empty and stderr says why; `start`, `wait`, `resume`, `done`, `snapshot` and `init` have no JSON (exit 2). The text is
UTF-8, whatever the locale says (text output too), indented by two spaces, with a list of plain values on one line.
Values the plan holds as TOML dates become ISO text; `nan` and `inf` become text.

**The order rule.** Lists of steps keep plan order (the runs in order, by stage order and run number, each run's
steps as it lists them, then the steps in no run); a field's list keeps the field's order (`depends_on`, `needs`,
`may_change`, ...), and so do plan.toml's (the project fields, the `[[sections]]` entries); every other collection is
sorted in natural id order, digit runs as numbers (`T-9` before `T-10`, `steps/T-9.md` before `steps/T-10.md`):
decisions, externals, file globs, tests, findings (by `where`, then code, step and message). So identical input gives
identical bytes, whatever the order of the plan's files and of the entries in them.

**`data` by command** (a step is `{"id", "title", "stage", "run", "kind", "status", "hours"}`, null where the plan has
no value; a blocker, note or gate is `{"kind", "id", "reason"}`):

| Command | `data` |
| --- | --- |
| `check` | `{"counts": {"step_files", "done_entries", "decisions", "externals", "runs", "sections": {<id>: n}}, "mentions", "suppressions"}` |
| `ready` | `{"steps": [step + "ready", "blockers", "notes", "gates"]}`, in plan order |
| `brief` | `{"step": step + "commit", "wait": {"on", "kind", "status", "note"}, "resumed": {"ts", "by", "note"}, "preamble", "fields": {<project field>: value}, "needs", "blockers", "notes", "gates", "depends_on": [{"id", "title", "status", "commit"}], "decisions": [{"name", "id", "value", "status", "date", "decided_by", "meaning"}], "sections": [{"section", "field", "number", "text"}], "may_change", "tests", "stop_rules", "brief_sections": [{"field", "heading", "value"}], "text", "dependents", "size": {"brief": {"bytes", "tokens"}, "also_read": [{"file", "bytes", "tokens"}], "total": {"bytes", "tokens"}, "max_tokens"}}`: `wait` null unless the step waits (`kind` and `status` those of the decision or external it waits on, null when `on` names none), `resumed` null unless the text's first line names a resume (the resume event's values, null where they are no text); `text`, `stop_rules` and the text fields in `fields` and `brief_sections` show decision references as the text output does (with `--raw` as written); `size` is that of the text `brief` prints with the same options (`also_read` in `[brief] also_read`'s order, only the files that are there; `max_tokens` null when there is no limit) |
| `run` | `{"run": {"id", "stage", "title", "review", "look"}, "steps": [step + "commit", "fields", "ready", "blockers", "notes", "gates"], "hours": [low, high]}`: a run script's input (the steps in the run's order, the `run = true` fields, the review lenses; `hours` the sum of the steps' estimates, null when no step has one); `commit` is the step's `commit` as the plan holds it (null when empty), so a script that resumes a run builds on the done steps |
| `who` | `{"path", "steps": [step + "via"]}` |
| `tests-for` | `{"all", "paths", "tests": [{"name", "steps"}], "steps": [step + "tests", "covers": [{"path", "via", "companion"}]], "left_out", "unmatched"}`: `all` as given, `paths` as given (relative to the repository, each once, in their order), `tests` in natural order of `name`, each with the steps that list it (plan order), `steps` in plan order with their `tests` field and the paths they cover (`via` the entry, `companion` the template or null), `left_out` the steps that cover a path but are open or dropped (without `--all`; plan order), `unmatched` the paths no step covers |
| `deps` | `{"step", "upstream": [step], "downstream": [step]}` |
| `affects` | `{"id", "type": "decision", "external", "section" or "step", "target": {...}, "steps": [step]}` |
| `graph` | `{"nodes": [...], "edges": [{"from", "to", "type"}]}` |
| `log` | `{"run", "range", "commits": [{"sha", "parents", "author_date", "commit_date", "subject", "steps": [{"id", "via": "trailer" or "recorded", "known"}]}]}`: `run` and `range` as given (else null), commits parents before children, dates in strict ISO 8601 with their offset, a commit's steps in its trailer's order (recorded ones in plan order), `known` false for an id the plan does not have |
| `verify` | `{"step", "sha", "run", "range", "commits": [log's commit + "scope": "checked", "not recorded", "no step", "plan only" or "merge"], "counts": {"commits", "scope_checked", "scope_not_recorded", "no_step", "plan_only"}}`: `step`, `run` and `range` as given, `sha` the full sha a step's check used (else null); a step's commit lists the step with `via` `"given"` when `--sha` named it and the commit does not carry its trailer |
| `status` | `{"today", "source", "run", "runs": [{"id", "stage", "title", "steps": [ids], "counts": {"open", "in_progress", "waits", "done", "dropped", "other"}, "hours": [low, high], "actual": {"steps", "minutes", "estimate", "ratio", "includes_waiting"}}], "next": N, "then": N, "decisions": [Q], "last_verify": {"ts", "event", "step", "sha", "by", "note"}, "remaining": {"runs": [R], "total": R}}` with N = `{"id", "stage", "title", "ready": [ids], "in_progress": [{"id", "since"}], "decisions": [{"id", "since", "age", "steps"}], "externals": [{"id", "title", "status", "steps"}], "waiting": [{"id", "on", "note", "steps"}], "dependencies": [{"id", "status", "run", "steps"}], "gates": [{"id", "title", "status", "steps"}]}`, Q as in `decisions` and R as in `times`: `today` the clock's date, `source` and `run` as given (else null); a run's `counts` by status (`other`: no step file or entry, or a status that is not one of the five), `hours` the sum of its steps' estimates (null without one), `actual` null when no done step of it has a time and an estimate; `next` null when no run is next; `then` the run after it, null unless the next run has no step ready or in progress (and with `--run N`); each list of `next` in natural id order, its `steps` the run's steps it holds back, in plan order; `last_verify` the last `verify` event (null without one), its values as the file holds them |
| `decisions` | `{"open", "decisions": [{"id", "value", "status", "means", "date", "decided_by", "superseded_by", "aliases", "topic", "meaning"}], "queue": [Q]}` with Q = `{"id", "since", "age", "steps", "topic"}`: `open` as given; the register in natural id order (with `--open` the open decisions only), its fields as decisions.toml holds them, `means` what the status means (`in_force`, `open`, `replaced`, `not_ours`; null for a status `[decisions] status` does not name) and `decided_by` who decided (below); the queue oldest first (`since` the date as ISO text, null when it does not read, and then last; `age` whole days from it to today; `steps` the steps it blocks, in plan order) |
| `diff` | `{"run", "span": {"start", "end"}, "from": S, "to": S, "snapshots": [S], "steps": [ids], "files": [{"path", "change", "step"}], "diff", "note"}` with S = `{"sha", "time", "label"}`: `run` as given (else null), `span` null without `--run` or without events (`end` null while the run has no `done` event), `from` and `to` the snapshots compared (`to` null: the files now; both null when no snapshot covers the run), `snapshots` the ones inside the run's span, `steps` the changed step ids in plan order, `files` every changed path (natural order; `change` git's `A`, `M`, `D`, `T`; `step` the step id of a step file, else null), `diff` the whole diff with `--full` (else null), `note` why there is nothing to compare (else null) |
| `doctor` | `{"tool": {"version", "sha256", "path"}, "checks": [{"name", "status", "value", "msg"}], "counts": {"ok", "warning", "problem", "skipped"}}`: `tool` the running `plan.py`; `checks` always the ten checks in their order (`status` one of `ok`, `warning`, `problem`, `skipped`; `value` the main fact as text: a version, a path, the pinned value, or null); each warning and problem is also a finding of the envelope (`W-DOCTOR-...` or `E-DOCTOR-...`, its `msg` the check's name and message) |
| `agents-md` | `{"call", "plan", "trailer", "lines"}`: `call` the command line that runs this `plan.py` on the plan from the working folder (`python3 -I tools/plan.py`, plus `--plan` or `--config` when needed), `plan` the plan folder as the block names it, `trailer` the trailer key, `lines` the block, one line each (what the text prints) |
| `times` | `{"source", "run", "steps": [{"id", "run", "kind", "status", "hours", "start", "end", "minutes", "source", "includes_waiting", "between_runs", "ratio", "note"}], "runs": [{"id", "start", "end", "minutes", "includes_waiting", "steps"}], "gaps": [{"from", "to", "minutes"}], "kinds": [{"kind", "steps", "median", "low", "high"}], "remaining": {"runs": [R], "total": R}}` with R = `{"id", "steps", "hours", "remaining": {"median", "low", "high"}, "no_reference": [{"kind", "steps", "hours"}], "no_estimate"}` (`hours` null when no open step has an estimate; `remaining` null, unknown, when open steps have no estimate with a reference; 0 only when there is no open step): every section whatever the flags (they choose the text's sections); `source` and `run` as given (else null); the done steps in plan order (`hours` null without an estimate; `minutes`, `start`, `end`, `source` and `ratio` null without a time, `note` saying why, or what a time leaves out; `between_runs` true for a git time that includes the wait between runs); a gap's `minutes` null when it is unknown (by git), negative when the runs overlap; a run's `steps` is how many of its steps have a time; times in ISO 8601 with their offset; minutes whole, ratios and hours rounded to 2 decimals, the same numbers the text shows |

## The graph

`graph` derives the plan's typed graph on every call; nothing is stored. Its nodes are the steps (step files and done
entries, in plan order), then the decisions, the externals, the file globs (`may_change` entries) and the tests, each
in natural id order, and the numbered sections (by `[[sections]]` entry, then number). A node's id is
`<type>:<the plan's id>` (`step:T-1`, `decision:D2`, `external:parts`, `glob:src/**`, `test:LampTests`,
`section:OC-3`), so ids of different kinds never clash; a step node adds title, stage, run, kind, status and hours, a
decision value, status and meaning, an external title, kind, status and mode, a section its `[[sections]]` id, number
and title.

An edge `{"from", "to", "type"}` joins two nodes; its type is the field that makes it: `depends_on`, `replaced_by`,
`decisions`, `mentions` (a decision a step's texts mention or refer to, as in `{D2}`), `needs` and `gates` (a stage's
count for each of its steps), `may_change`, `tests`, a project field with a `ref`, and `superseded_by` (from a replaced
decision to its successor). A reference to something that is no node (an unknown id, a need that names no external, a
missing section number) gives no edge: `check` reports it. Edges are sorted by their from node, their type, then their
to node.

`--mermaid` prints Markdown with one flowchart per stage that has a step that is not done or dropped: those steps and
the steps they depend on (a class per status), an arrow from each dependency, and the externals that still block them
(dashed) or are still pending as their gates (dotted, labelled `gate`), as readiness finds them.

## Writes and malformed files

- **Every write is atomic** (`write_text_atomic`): the new text goes into a temporary file in the same folder
  (`.<name>.<random>.tmp`, which no plan file pattern matches), is flushed and fsynced, then replaces the file with
  `os.replace`; the new file keeps the old one's permissions. A reader, or a crash, sees the old file or the new one,
  never a part (a crash may leave the hidden temporary file behind; nothing reads it). `convert/notes.py` writes the
  same way.
- **Read commands write nothing:** `check`, `ready`, `brief`, `run`, `who`, `tests-for`, `affects`, `deps`, `log`, `times`, `status`,
  `decisions`, `diff`, `verify` (and
  git runs read only, without optional locks; `verify --record` adds one line to `events.jsonl`; `diff` against the
  files now lets git work on a copy of the plan repository's index in the system's temporary folder, removed
  afterwards) and `graph`, which writes its two files only where `--out` says. There is no plan-wide lock: one
  writer at a time (two state changes at the same moment may each write `events.jsonl` from the same old text, and
  one of their events is lost; the step files stay whole).
- **Free text** (`--note`, `--force`, `--by`, a snapshot's label) goes in on one line: its line breaks become
  spaces; other characters are kept as given (the TOML front matter escapes them).
- **Front-matter edits are verified.** A step file is text that people edit, and `tomllib` cannot write TOML, so an
  edit replaces only the values of the keys it sets, where they stand, and keeps every other byte: a value in any of
  TOML's four string forms (`"basic"`, `'literal'`, multi-line `"""..."""` and `'''...'''`), an array over
  several lines, a date, an inline table; quoted keys and comments stay. A single-line literal string stays one when the
  new value fits. A missing key gets a line of its own at the end of the top level (before the first table). Strings
  are written by a TOML-safe encoder that escapes the quote, the backslash and every control character, U+007F among
  them (`json.dumps(..., ensure_ascii=False)` leaves U+007F raw, which TOML rejects). The edited front matter is
  parsed again and compared with the old one: unless exactly the intended keys changed, to exactly the intended
  values, nothing is written and the command exits 3.
- **A malformed file** stops every command that reads it with one line per such file on stderr,
  `<file>:<line>:<col>: <message>`, nothing on stdout and exit 2: a TOML file or a step's front matter that is not
  valid TOML (`steps/T-3.md:5:7: not valid TOML: Invalid value`), a file that is not valid UTF-8
  (`rules.md:2:1: not valid UTF-8 (byte 0xfe)`), and in `convert/notes.py` a `notes.json` that is not valid JSON or
  not an array of notes. The file is named relative to the plan folder (`plan.toml`, or the `--config` path as
  given). A file that cannot be read at all (a missing `--scan` file) exits 2 with `plan.py: <file>: cannot read it
  (...)`. Valid TOML of the wrong shape (`decision = 5`, an `order` that is no list) is a finding instead
  (`E-DECISION-FIELD`, `E-DONE-FIELD`, `E-STAGE-FIELD`).

## The git link

`plan.py` reads the project's git history; it never writes into a project repository (only the plan's own history
repository gets commits: `snapshot`, below: the plan history). One layer (`Git` in plan.py) runs every git call:

- **git**: the one `PATH` finds, 2.22 or newer (for `%(trailers:key=…,valueonly,separator=…)`); none: exit 4 with
  `plan.py: git not found on PATH ...`.
- **How it is called**: with an argument list, never through a shell; with `--no-optional-locks` and
  `GIT_OPTIONAL_LOCKS=0`, so no call rewrites the project's index (a plain `git status` may refresh it),
  `GIT_TERMINAL_PROMPT=0`, `GIT_NO_REPLACE_OBJECTS=1` (the history as committed, without `git replace`) and
  `GIT_NO_LAZY_FETCH=1` (below), and with `-c core.fsmonitor=false` (no call runs the repository's fsmonitor hook or
  starts its daemon); without
  the variables that would send git to another repository (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`,
  `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_COMMON_DIR`, `GIT_NAMESPACE`); with `-c
  core.quotepath=false` and `-z` where git prints paths, strict ISO dates (`%aI`, `%cI`), commit messages as UTF-8 and
  no signature checks. A call that fails, or runs longer than 30 seconds, stops the command with one line and exit 4.
  Calls are batched: one `git log` for a range with every commit's trailers, one `git diff-tree --stdin -r -M
  --name-status` for the changes of many commits, one `git cat-file --batch-check` to resolve many revisions (they go
  in on stdin, so a name that starts with `-` is never an option); `git merge-base --is-ancestor` answers one ancestry
  question. Revisions from the command line are resolved to shas before they reach any other git call.
- **The repository**: `[project] repo`, relative to the plan folder, which must be the top folder of a work tree
  (`git rev-parse --show-toplevel`, compared as the same folder, so another letter case on a file system that ignores
  case names it too; a folder inside one is a configuration error, exit 2, since `may_change` paths are relative to
  the top); else the repository that holds the plan folder. A plan folder with a `.git` of its own needs `[project]
  repo`, else exit 2 naming the key: git would find that repository. Under `[history] vcs = "nested-git"` that `.git`
  is the plan history, and `repo` may not name the plan folder itself (exit 2). No folder or no repository there:
  exit 4.
- **The integration branch**: `[project] branch` (`refs/heads/<branch>` first, then the name as a revision), else
  `HEAD`. Commits are found by trailer and by recorded commit only among the commits its tip reaches.
- **A commit's steps**: the values of its `[git] trailer` lines (`git commit --trailer "Plan-Step: T-3"`; a fix
  commit carries one per step it touches, and one trailer may list several ids separated by commas); a commit without
  such a trailer belongs to the steps that record it (a step file's `commit`, else its done-file entry's, 7 to 64 hex
  digits; an abbreviation names the one commit it starts); else to no step.
- **The plan folder in the project repository**: when the plan folder lies inside the project repository's work
  tree below its top (both folders with links resolved), the paths inside it, and the plan folder's own path (a
  gitlink), are the plan's own files, never the product's. `V-SCOPE` (in `done` and `verify`) and `V-LEFTOVER` never
  flag them, and a commit that changes only them and names no step is no `V-ORPHAN`: `verify` and `log` show it as
  `plan only` and count it in their summaries (`..., 0 naming no step, 1 plan only; ...`; `verify --json`: scope
  `plan only`, counts `plan_only`), and git times look past it for the commit before a step's commit. A commit that carries a step's trailer is that step's commit, whatever it
  changes, so plan-only commits should carry none. A plan folder outside the work tree, or one that is the
  repository's top folder, changes nothing.
- **The commits of a run** (`log --run N`, `verify --run N`), as `[git] run_commits` sets them. A commit whose trailer
  names steps of `[[run]]` tables, or that such steps record, is a step commit of the latest of those runs (plan
  order), so a review's fix commit that also names a step of an earlier run belongs to the review's run.
  - `"branch"` (the default): every commit on the integration branch belongs to exactly one run, once the plan has a
    commit. Run N's commits are the ones its step commits reach and neither the step commits of the runs before it
    nor the parents of the plan's earliest step commit reach; the newest run with step commits also takes every
    commit up to the branch's tip. In a linear history that is `<the last step commit of the run before>..<the last
    step commit of run N>` (the newest run: `..<tip>`; the first: from the parent of its first step commit): a commit
    between two runs that names no step belongs to the later run (its gate sees it), one after the newest run's last
    step commit to that run.
  - `"steps"`: each run is its own span. Run N's commits are the ones its step commits reach and neither the step
    commits of the runs before it nor the parents of its first step commits reach, and no run reaches past its last
    step commits. A first step commit is one of run N's that reaches no other step commit of run N: the earliest in a
    linear history, and one per line when a merge joins lines that hold step commits of run N, whichever parent the
    merge names first. In a linear history run N is
    `<the first step commit of run N>^..<the last step commit of run N>`. A commit before a run's first or after its
    last step commit belongs to no run, so no gate sees it; one that names no step between two step commits of the
    same run is still that run's (a `V-ORPHAN` there). Before and after follow ancestry, not time: a commit that a
    merge brings in belongs to the first run whose step commits reach it, however old it is, unless it lies before one
    of that run's first step commits (so a side line that forked long ago brings the branch's commits since the runs
    before into its run). A merge after a run's last step commit belongs to no run, so the merge that brings a run's
    side line in should carry a step's trailer: it is then one of the run's step commits, and `verify` checks what it
    brings in (else check it with `verify --range A..B`). Choose `"steps"` for a branch that several plans or other
    work share: the commits of the others between the runs (which no rule by path can tell apart when their paths lie
    inside the steps' `may_change`) are then no `V-ORPHAN` of the next run. Check the gaps with `verify --range A..B`
    when they matter.

  Under both, a run whose steps name no commit on the branch has no commits, and runs are taken to follow plan order
  on the branch. `run_commits` changes only `--run N`: plain `log` (every step of the plan, up to the branch's tip),
  `log --range` and `verify --range A..B` stay as they are, and so does `check --git` (its `V-ORPHAN` is about steps,
  not commits).
- **The leftover check** (for `V-LEFTOVER`): `git status --porcelain -z --untracked-files=all` under
  `GIT_OPTIONAL_LOCKS=0`: the uncommitted changes and untracked files, while `.git/index` stays byte for byte as it
  was, its time stamp too, even when its stat data is stale. It runs the repository's clean and process filters as
  any `git status` does (Git LFS among them); when it fails or runs too long (a filter program that is missing), the
  check says `V-LEFTOVER not checked: <why>`, a warning like every leftover, and the command goes on.
- **Paths in messages**: a path from git that holds a control character, a quote, a backslash, a line separator or
  bytes that are not UTF-8 is shown in double quotes with C escapes, as git quotes it (`"docs/a\nb.md"`,
  `"x\377.md"`): every finding stays one line, in text, in the change log and in JSON.
- **A shallow clone** stops every command that reads the history (exit 4, `git fetch --unshallow` there): commits
  beyond its boundary would look missing and the boundary commit as if it added every file. A **partial clone**
  never fetches what it lacks (`GIT_NO_LAZY_FETCH=1`, git 2.44 and newer): a call that needs a missing object fails
  with exit 4 and git's message instead of reaching the network.
- **HEAD**: with `[project] branch` empty and HEAD detached, each command that reads the history says on stderr that
  the integration branch is that commit (set `[project] branch` to check against a branch). A repository without a
  commit yet exits 4 (`no commit yet on <branch>`), whether or not `[project] branch` names that branch.
- **An abbreviation** that starts more than one commit is reported as ambiguous (`V-SHA`, `V-DEPS`, the times note),
  not as missing: record more of its digits.
- **The environment**: `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_COUNT` with its `GIT_CONFIG_KEY_<n>` and
  `GIT_CONFIG_VALUE_<n>`, `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM`, `GIT_CEILING_DIRECTORIES`,
  `GIT_ATTR_SOURCE` and `GIT_EXEC_PATH` pass through to git on purpose (the user's own configuration); the options
  plan.py sets on the command line (`core.fsmonitor`, `core.quotepath`, and for the plan history `core.hooksPath`)
  win over them.

### The git checks

`done`, `verify` and `check --git` check commits against the plan. Each finding has a `V-` code; the command sets its
severity, and its text line names the code (`ERROR: commit 1a2b3c4: V-SCOPE Assets/x.cs: outside the may_change of
T-3`; `where` is `commit <short sha>` for a finding about a commit, else the step's file).

| Code | Checks | In `done` | In `verify` |
| --- | --- | --- | --- |
| `V-SHA` | the commit exists (resolved in one `cat-file --batch-check` with the other revisions) | refuses | error |
| `V-ANCESTOR` | the integration branch reaches it | refuses | error |
| `V-DEPS` | every dependency is done (a dropped one counts by its `replaced_by`) and its recorded commit is in the repository and an ancestor of this one; a dependency that waits, for a step whose kind is in `[steps] proceed_past_waits` | refuses; the waiting one is recorded | error; the waiting one a warning |
| `V-TRAILER` | the commit carries `<[git] trailer>: <step>`; a step closed before this tool (one without a `done` event in `events.jsonl`) is linked by its recorded commit instead and needs none; an id the trailer names that the plan does not have | recorded | error |
| `V-SCOPE` | every path the commit changes, both sides of a rename, is covered by the `may_change` of its steps (all of them, for a commit that names several) or goes with a covered path as a companion; a path under `[git] protected` is always reported. A merge that names a step is compared with its first parent: what it brings to the branch (the side line and any change of its own). A commit whose steps record no `may_change` (a done-file entry), and a commit that names no step, have their scope not recorded: never flagged, their protected paths still reported. A merge that names no step reports each change of its own (against every parent, `git diff-tree --cc`: an "evil" merge, a conflict resolved with new text), protected or not | recorded | error |
| `V-ORPHAN` | run and range: a commit that names no step (no trailer, recorded by no step; a merge is none, a commit whose trailer names only ids the plan does not have gets `V-TRAILER` instead); a step that is open, in progress or waits while commits of the run or range carry its trailer; and the reverse, in `--run N`: a step of the run with a step file that is done but records no commit (`""` or `none`), whose kind `[steps] close_without_commit` does not list, that no commit of the run carries the trailer of and that no forced `done ... none` closed | — | error (`check --git`: on the whole branch, a warning) |
| `V-LEFTOVER` | uncommitted changes and untracked files under the `may_change` of the steps checked (companions count) | on stderr only | warning (step and run, not range) |

The ancestry questions are answered from one walk over the integration branch (`git log` of its tip, with each
commit's parents and trailers), the changes come from one `diff-tree --stdin` for all commits, the trailers of a commit
off the branch from one `git log --no-walk`. `done` with a sha makes five git calls (three of them at the same
time); `verify` makes about as many, whatever the number of commits.

### Events and the clock

`events.jsonl` in the plan folder is the tool's own log, one JSON object per line with the keys `ts` (ISO 8601 with
the offset, to the second), `event` (`start`, `done`, `wait`, `resume`, `force`, `verify`), `step`, `sha`, `by` and
`note`, in that order. Only state changes and `verify --record` write it, and only at its end: the old bytes and the
new lines go through the atomic write, so with one writer at a time the file only grows, and a crash leaves the old
file or the new one. `done`
writes a `done` event (after a `force` event when it was forced); `start` a `start` event (after a `force` event when
it was forced); `wait` a `wait` event and `resume` a `resume` event (both with the note `on <id>: <note>`); `verify
--record` a `verify` event. `brief` reads the `resume` events (above: `brief`). Its clock is
the local time with its offset; the change-log line's date comes from the same clock, and so does today, from which
`status` and `decisions` count the ages of open decisions. A file that is not JSON Lines
stops the commands that read it (`verify`, `check --git`, `done` with a sha, `times` and `status` when they read
events, `diff --run`, and `brief` of a step that is open or in progress) with one line and exit 2.

### Actual times and the remaining time

`times` measures each done step (status `done`) in one of two ways:

- **events**: from the first `start` event of the step's last round of work (a round ends with a `done` event) to its
  last `done` event, less the minutes it waited in that round (from each `wait` event after the start to the
  `resume` event after it, or to the `done` event): the note says how many minutes were left out, and, for a step
  with more than one round of work, that the last one is timed. The events count in the file's order; a
  step whose start event is stamped after its done event has no time by events (the note says so).
- **git**: from the commit before the step's recorded commit (the commit's first parent) to that commit, by author
  date (it survives a rebase or an amend). Such a gap includes whatever happened before the step began (the waiting
  between runs, a pause), so it is labelled `includes waiting`. When the commit before names no step of the step's
  own run (by trailer or recorded commit), as for the first step of a run, whose commit before ends the run before,
  the gap includes the wait between the runs: the step keeps its minutes but is marked (`between_runs` in JSON;
  `git (includes the wait before the run; not in the reference or the span)` in text) and is left out of the kinds'
  reference, the run's span and `status`'s actual time. No time when the step records no commit (`none`, a done
  entry without one), the commit is not in the repository (or its abbreviation is ambiguous) or has no commit before
  it, another step records the same commit (several steps in one commit cannot be told apart), or the commit is older
  than the one before it.

By default a step with a round of events is timed by its events, any other by git (and git is read only when such a
step records a commit); `--source` takes only one of them. Minutes count as a clock shows them: each time is cut to
its minute, so 09:58:40 to 10:01:05 is 3 minutes, and the minutes of consecutive steps add up to their span. A run's
span runs from its earliest step start to its latest step end (the steps marked between runs left out; by git a run's
span therefore starts at the commit of its first step). A gap between two runs is known only when the later run's
start is a `start` event: by git it is `unknown` (null in JSON), never 0; a later run that starts before the earlier
one ends `overlaps` (a negative number in JSON).

**The ratio** of a step is its actual minutes against its estimate: the midpoint of `hours` [low, high], in minutes
(`ratio = minutes / ((low + high) / 2 × 60)`; `hours` must be two finite numbers with 0 ≤ low ≤ high and high > 0,
else the step has no estimate; `check` reports such hours as `E-HOURS`). A kind's **reference** is the ratios of its
done steps, except the ones marked between runs and times of 0 minutes (a start and a done in one clock minute: under
a minute, no measure; the step's note says `under a minute: not in the reference`, and `status` leaves it out of its
run's actual time too): the median (the middle one, or the mean of the two middle ones; Python's `statistics.median`)
and the range (the lowest and the highest). An open
step's **remaining time** is its kind's median ratio times the midpoint of its hours, its range the kind's lowest and
highest ratio times that midpoint; the sums per run and in total are those of the steps whose kind has a reference. A
kind none of whose done steps has a ratio has **no reference**: its open steps are listed apart with their hours, and
so are open steps without an estimate. The reference always comes from every done step of the plan, also with
`--run N` (the text says so, and `--by-kind` with `--run N` shows that run's done steps only). Hours and ratios are
rounded to 2 decimals as Python's `round` does it: half to even (31.625 h shows as 31.62).

## The plan history

`[history] vcs = "nested-git"` keeps the plan's history in a git repository of its own in the plan folder
(`<plan>/.git`, the plan folder its work tree); `vcs = "none"` (the default) keeps folder copies in `.history/`. There
is no third way, such as the plan's history in the project's own repository (`project-git`): it is not built, so
`doctor` has no check for it. `doctor` checks the plan history and whether the project repository keeps out of the
plan folder (above: doctor).

- **Every git call** on the plan repository passes `--git-dir=<plan>/.git --work-tree=<plan>`, so git never looks for
  a repository around the plan folder: the project's repository (or any outer one) is never read or written by
  `snapshot` and `diff`. Before the first call the plan folder must have a `.git` folder of its own (not a link, not
  a `gitdir:` file that points to another repository's git folder), `git rev-parse --show-toplevel` must name the
  plan folder, and the repository may track only the plan's files (the ones a snapshot commits, below); else exit 4,
  before anything is written. So the plan folder may not be the top folder of the project's repository: a snapshot
  would commit into the project's current branch, with whatever its user has staged; and `[project] repo` may not
  name the plan folder itself (exit 2). The calls run as the git link's do (no optional locks, a 30 s timeout), with
  no hook of the plan repository (`core.hooksPath` points at nothing, `core.fsmonitor` is off: no code from the plan
  folder runs), and snapshot commits are not signed (a signing prompt would hold up an agent). `diff` against the
  files now works on a copy of the plan repository's index in a temporary folder (a porcelain `git diff` refreshes
  and writes the index, also without optional locks), so it writes nothing in the plan folder, `.git` included.
- **What a snapshot commits**, by explicit path (`git update-index --add --remove` with the paths on stdin; never
  `git add -A`): `plan.toml`, `.gitignore`, `decisions.toml`, `externals.toml`, the done file, `events.jsonl`, the files
  of `[files] scan` and `[[sections]]`, `steps/*.md`, `stages/*.toml`, the `--config` file when it lies in the plan
  folder, and what `[history] track` names (read as `may_change` entries are, relative to the plan folder) — of the
  files git sees there (tracked ones, and untracked ones no ignore file excludes); a deleted one is committed as
  deleted. Never `.history/`, `.git`, or a temporary file of the atomic write. The commit's message is the label, its
  author and commit time the tool's clock (`PLAN_TEST_NOW` in tests); the author is git's identity (`user.name` and
  `user.email`, or the `GIT_AUTHOR_*` and `GIT_COMMITTER_*` variables).
- **Starting it:** `snapshot --init-repo <label>` runs `git init` in the plan folder, adds `.history/` and `.DS_Store` to
  the plan folder's `.gitignore`, then takes the first snapshot. A plan folder with a `.git` already is refused (exit
  3): when that is the plan history, snapshots go on without `--init-repo`.
- **An outer repository** (the project's, when the plan folder lies inside it) sees the plan folder as an embedded
  repository: `git status` there lists it as one untracked folder, and `git add` of it would record a gitlink (a
  pointer to the plan repository's commit, warning "adding embedded git repository"), not the plan's files. The tool
  never changes an outer repository. To keep it clean, ignore the plan folder there (`<plan folder>/` in the outer
  `.gitignore`, or in `.git/info/exclude` for one clone only); a plan folder the outer repository tracks already
  stays tracked until `git rm -r --cached <plan folder>` there. `[project] repo` then names the project repository
  (required as soon as the plan folder has a `.git`, above: the git link).
- **No restore command:** git restores a plan repository. A file as a snapshot had it: `git --git-dir=<plan>/.git
  --work-tree=<plan> restore --source=<sha> -- steps/T-3.md` (or `checkout <sha> -- steps/T-3.md`); the whole plan:
  `... restore --source=<sha> -- .`; the log: `git --git-dir=<plan>/.git log --stat`.
- **For a run's review**, `diff --run N --stat` lists the steps whose files changed during run N, `--full` shows the
  edits. The window runs from the last snapshot at or before the run's first start event to the first snapshot at or
  after its last done event, so take one before a run and one after it (`snapshot before-run-3`, `snapshot
  after-run-3`); a snapshot that a step's agent takes before it edits plan files lies inside the run.

## Status and the decision queue

`status` is what the orchestrator reads before a run; `run N --json` then hands the run's steps to a run script.

- **Per run**: its steps by status, the sum of their estimates, the **actual time** of its done steps against their
  estimates (the minutes of the done steps that have both a time and an estimate, as `times` measures them, except
  a git time that includes the wait between runs, against the midpoints of their hours: `ratio = minutes / (sum of midpoints × 60)`) and, while it has open steps, their
  remaining time (as `times --remaining` gives it per run).
- **The next run** is the first run in plan order with a step that is open, in progress or waits; `--run N` describes
  run N instead. A run with a step left open on purpose (it waits for an answer) stays the next run, and status
  says why; when none of its steps is ready or in progress, status describes the first run after it with an open
  step as well (`then run N`), so its blockers show too; `status --run N` or `run N` show any other run. For the
  next run, status lists its ready steps, its steps in progress (since the start event of their open round of
  work, from `events.jsonl`), and what holds its
  steps back, from their readiness (below): the open **decisions** (with their date and age; a step that waits on
  one counts too), the start **externals**
  that are not met and the needs that name no external, the **waiting** steps (its own steps that wait, with their
  `wait` table's `on` and `note`, and the dependencies that wait), and the **dependencies** outside the run that are
  not done (a dependency inside the run that is open, in progress or waits only orders the run); then its **gates**.
  Each with the steps of the run it holds back.
- **The question queue**: the open decisions (status meaning `open`), oldest first (by `date`, then natural id order;
  a decision whose date does not read comes last), each with its **age** in whole days from its date to today, and
  the **steps it blocks**: the steps that are open, in progress or wait and name it in `decisions` (directly or by an
  alias), or wait on it (`wait.on`). `decisions` prints it under the register, with each decision's `topic`.
- **The last recorded verify**: the last `verify` event in `events.jsonl` (`verify --record`).
- **The remaining time**: the total of `times --remaining`, with the same reference and numbers.

`status` reads git exactly when `times` would (a done step without a round of events that records a commit; `--source
events` never does). Today is the date of the tool's clock, which `PLAN_TEST_NOW` sets in tests.

## Brief size

An agent reads a step's brief before it works on the step, and with it the files every agent reads, such as the
plan's `rules.md`. A long read costs an agent accuracy, so `brief` says how big that read is. Its last line gives the
size of the brief, of each file `[brief] also_read` lists, and their total, in bytes and in tokens:

    Brief size: 3210 bytes (≈ 803 tokens); also read: rules.md 20480 bytes (≈ 5120 tokens); total 23690 bytes (≈ 5923 tokens)

- **Bytes** are exact: the UTF-8 bytes of the text `brief` prints above this line (with `--raw`, of the text as
  written), and of each file's text with LF line ends (a copy with CRLF line ends counts the same).
- **Tokens** are an estimate: bytes / 4, rounded. The tool has no tokenizer; the real count depends on the model and
  the text (4 bytes a token is the rule of thumb for English prose). Use them to compare steps and to watch a plan
  grow, not as a model's exact count.
- **What counts:** the brief and the files `[brief] also_read` lists (default: `rules.md`, when the plan folder
  holds one). The prompt that starts the agent and the files a step's text sends it to are not counted.
- **The limit:** with `[brief] max_tokens = N`, a total above N tokens is the warning `W-BRIEF-SIZE` (on stderr; with
  `--json` in `warnings`), and the line ends with `; limit N tokens`; `brief` still prints the brief and exits 0. The
  default, `0`, sets no limit. `check` builds no brief, so it reports no size, with or without `--strict`: run
  `brief` (or `brief --json`, whose `size` holds the same numbers) on a run's steps before the run starts.

## Readiness: blockers, notes and gates

One rule set answers for `ready`, `brief` and `run`, and `check` applies the same rules to report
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
`depends_on` may not form a cycle (`E-DEP-CYCLE`: one error per group of steps that depend on each other in a circle,
found in one pass, with a path that reads "depends on" and passes every step of the group, such as `T-1 → T-2 → T-1`,
or `T-1 → T-2 → T-3 → T-2 → T-1` for two cycles that share `T-2`).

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
first. `who` lists direct matches only; the scope check (`V-SCOPE`, `V-LEFTOVER`) and `tests-for` count companions
(a changed `.meta` file brings the tests of the steps that cover the file or folder it goes with).

## Decisions and their mentions

**The register.** Each decision has one id; `aliases` are other names for it. An alias that equals a decision id, or
that two decisions list, is an error when the plan loads (`E-DECISION-ALIAS`): it names no decision, `check` reports
it (and every step that names it), and `brief` of such a step stops with exit 1 instead of printing a value. A
replaced decision's `superseded_by` must be a decision; following the chain must end in a decision in force, without
a loop (`E-DECISION-CHAIN`).

**Mentions.** `check` reads every step's text, every field the schema marks `text = true` (the core `stop_rules`, and
project fields such as a free-text field), the files of `[files] scan` and `--scan` files. A mention is a decision id
or alias as a whole word, then a space or separators, then the answer, then a boundary (no letter, digit, `_` or `-`).
A separator that starts with `-`, such as `->`, may follow the id without a space (`D2->b`). The names are found
through a tree of their characters, so thousands of decisions cost about what a few cost:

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

**Decision references.** Write `{D2}` (a decision id or alias between braces) where a text relies on a decision's
value instead of restating it: `brief` shows the decision in its place, `D2 = b+c (binding, 2026-12-10)` (the id, the
value, the status as `decisions.toml` holds it, the date; an alias shows its decision's id; a name that is no
decision stays as written), and `brief --raw` the text as written. `check` reads references wherever it reads mentions
(step texts, `[files] scan`, `--scan` files):

- a name that is no decision id or alias (a typo, a removed decision) is an error (`E-REF-UNKNOWN`), and so is an
  ambiguous alias (`E-DECISION-ALIAS`);
- a replaced decision is an error that names the decision in force (`E-REF-REPLACED`): refer to that one;
- an open decision is a warning (`W-REF-OPEN`): `brief` shows the value it holds now, which may still change;
- a decision in force, or one that is not ours to decide (a status that `[decisions] status` maps to `not_ours`), is
  fine.

A reference names its decision as a mention does: a step's front matter should list it (`W-DECISION-UNNAMED`), and
`affects` and the graph count it. It is no mention: `{D2} a` is never compared with D2's value, so one line never gets
both findings.

What counts as a reference: the braces hold one name without spaces, and the name is a decision id or alias, or has
the shape of the register's names, the same letters with other digits (with D1 and D2 in `decisions.toml`, `{D9}`
is a reference to an unknown decision). Everything else in braces is left alone: `{path}`, `{name}`, TOML inline
tables (`{ on = "D2" }`), JSON (`{"D2": 1}`), braces after `$` (template literals such as `${D2}` in a script) and
doubled braces (`{{D2}}`, as templates write them). So a typo in another shape is no reference and gets no finding:
`{d2}`, `{D-2}`, `{D2a}`, `{DD2}` and `{D2 }` stay as written in the brief, without a value. To write a reference
literally, put a backslash before it: `\{D2}` (Markdown shows it as `{D2}`).

**Ignore directives** (the marker is `[decisions] ignore`). `plan-check: ignore D2: <reason>` (one or more known
decision or step ids, then a colon) skips only those ids on its line: their mentions and references, and step-id
warnings; the other checks still read the text before the marker, and forbidden-line patterns the whole line. The
reason after the colon is not read. Any other form, such as v0's `plan-check: ignore` or `plan-check: ignore:
<reason>`, skips the whole line. A directive whose id list names something that is no decision, alias or step id (a
typo, a removed id) skips the whole line too, and `check` warns (`W-MENTION-IGNORE`), since it hides every check on
that line. The summary counts every directive (`N suppressions`). A directive concerns `check` only: `brief` still
shows the references on its line.

**Findings.** Every check reports a record `(code, severity, where, step, msg)`: `code` is `E-<AREA>-<WHAT>` for an
error and `W-<AREA>-<WHAT>` for a warning (the git checks use `V-<WHAT>`); `where` is a plan-relative file with
`:<line>` when known; `step` the step id or empty. The text line is `ERROR: <where>: <msg>` or
`warning: <where>: <msg>`; `--json` gives `{"code", "where", "step", "msg"}`. Codes so far:

| Area | Codes |
| --- | --- |
| configuration | `W-CONFIG-KEY` |
| loading | `E-DECISION-ID`, `E-DECISION-DUP`, `E-DONE-DUP`, `E-DONE-FIELD` (the done file is no array of `[[step]]` tables, or an entry's id is no string), `E-STAGE-DUP`, `E-RUN-DUP`, `E-FRONT-MATTER`, `E-STEP-ID`, `E-STEP-DUP`, `E-SECTION-DUP` (malformed TOML is no finding: exit 2, above) |
| decisions and done entries | `E-DECISION-ALIAS`, `E-DECISION-FIELD` (also `aliases`, `decided_by`, and a decisions.toml that is no array of `[[decision]]` tables), `E-DECISION-STATUS`, `E-DECISION-SUPERSEDED-BY`, `E-DECISION-CHAIN`, `E-DONE-STATUS`, `E-DONE-TWICE` |
| stages and runs | `W-ORDER-MISSING`, `E-RUN-STAGE`, `E-RUN-STEP`, `E-RUN-TWICE`, `W-DONE-NO-RUN`, `E-RUN-MISMATCH`, `E-STAGE-MISMATCH`, `E-STAGE-FIELD` (a stage's `needs` or `gates` is not a list of strings; `order` is no list of strings; `stage` or `run` is no array of tables; a `[[stage]]` without a text id or a `[[run]]` without an integer id, left out; a run's `stage`, `title` or `look` that is no text, or `steps` or `review` that is no list of texts) |
| step fields (the schema) | `E-STEP-ID-PATTERN`, `E-FIELD-MISSING`, `E-FIELD-TYPE`, `E-FIELD-ENUM`, `E-FIELD-REF`, `W-FIELD-UNKNOWN`, `E-KIND`, `E-STATUS`, `E-HOURS`, `E-DONE-NO-COMMIT`, `W-SCOPE-MISSING`, `E-DEP-UNKNOWN`, `E-DECISION-UNKNOWN`, `E-DECISION-REPLACED`, `E-DECISION-ALIAS` |
| externals.toml | `E-EXTERNAL-ID` (no id, or one with spaces), `E-EXTERNAL-DUP`, `E-EXTERNAL-FIELD` (title, kind, mode, since, met_on, note; or not an array of tables), `E-EXTERNAL-STATUS`, `W-EXTERNAL-KEY` |
| readiness and schedule | `E-DEP-DROPPED`, `E-DEP-ORDER`, `E-DEP-CYCLE`, `W-NEED-TEXT`, `W-GATE-TEXT`, `E-EXTERNAL-MODE`, `E-NEED-DROPPED` |
| texts | `E-MENTION-VALUE`, `E-MENTION-REPLACED`, `W-MENTION-PARSE`, `W-MENTION-IGNORE` (an ignore directive names an unknown id), `E-REF-UNKNOWN`, `E-REF-REPLACED`, `W-REF-OPEN`, `E-DECISION-ALIAS` (a reference to an ambiguous alias), `W-DECISION-UNNAMED`, `E-FORBID`, `E-SECTION-MENTION`, `W-STEP-MENTION`, `W-FILE-MISSING` |
| queries (exit 1, on stderr or in the JSON) | `E-ID-UNKNOWN` (`affects` or `deps` of an id the plan does not have, or `affects` of a section number its file does not have) |
| file scope (`may_change`) | `E-GLOB-SYNTAX`, `E-GLOB-SEGMENT`, `E-GLOB-BAREDIR` |
| `start` refuses (exit 3, on stderr) | `E-START-STATUS` (a step that is done, dropped or waits), `E-START-BLOCKED` (one per blocker, its kind in brackets) |
| `wait` and `resume` refuse (exit 3, on stderr) | `E-WAIT-STATUS` (a step that waits already on something else, or is done, dropped or of another status), `E-RESUME-STATUS` (a step that is done, dropped or of another status) |
| `done` refuses (exit 3, on stderr) | `E-DONE-CONFLICT` (done at another commit), `E-DONE-DROPPED`, `E-DONE-NONE` (`none` for a kind that must close with a commit); and the git checks `V-SHA`, `V-ANCESTOR`, `V-DEPS` |
| the git checks (`done`, `verify`, `check --git`; the command sets the severity) | `V-SHA`, `V-ANCESTOR`, `V-TRAILER`, `V-DEPS`, `V-SCOPE`, `V-ORPHAN`, `V-LEFTOVER` |
| `doctor` (a problem is an error, exit 1) | `E-DOCTOR-GIT` and `W-DOCTOR-GIT` (a version it cannot read), `E-DOCTOR-PLAN`, `E-DOCTOR-CONFIG` and `W-DOCTOR-CONFIG` (unknown keys), `E-DOCTOR-FILES`, `E-DOCTOR-VERSION` and `W-DOCTOR-VERSION` (none pinned), `E-DOCTOR-SHA256` and `W-DOCTOR-SHA256` (none pinned), `E-DOCTOR-REPO` and `W-DOCTOR-REPO` (a detached HEAD), `E-DOCTOR-HISTORY` and `W-DOCTOR-HISTORY` (no snapshot yet), `W-DOCTOR-IGNORE` |
| `agents-md` (exit 0) | `W-AGENTS-PATH` (the block holds a placeholder for a path outside the working folder) |
| `brief` (exit 0, on stderr or in the JSON) | `W-BRIEF-SIZE` (the brief and the `also_read` files come to more than `[brief] max_tokens`), `W-BRIEF-READ` (`[brief] also_read` names a file that is not there) |

## Converting an old single-file plan: convert/notes.py

    python3 -I convert/notes.py [--plan DIR] notes OLD.md [--from-heading TEXT] [--out FILE]
    python3 -I convert/notes.py [--plan DIR] check [--stage S]

A one-time helper, moved out of `plan.py`: `notes` lists an old plan's add-on notes (`- From <somewhere>: ...`) into
`<plan folder>/notes.json` (owner patterns: `--step-id`, `--owner-line`, `--stage-heading`); `check` sees that every
note was merged into a step (its `merged_notes` field, `--field`) or dropped with a reason in a `dropped*.md` file
(`- <note id>: <reason>`), and prints `N notes; N errors` (exit 1 on errors). `--plan` defaults to the working
directory. A malformed `notes.json`, step front matter or `dropped*.md` stops it with one line
`<file>:<line>:<col>: <message>` and exit 2, as in `plan.py`.

## Tests

    python3 -I -m unittest discover -s tests

Run from the repository root; `unittest` only; the suite stays under 60 s.

- `tests/plantest.py`: shared helpers. `PlanTestCase.fixture(name)` copies a fixture into a temporary folder,
  `plan(dir, ...)` runs `plan.py --plan dir ...` inside the test process (`call_plan`: `main(argv)`, a fresh load each
  time, in the working folder and with the clean environment a separate process would get; about 3 ms against 55 ms
  for a process start), `cli(dir, ...)` as a separate `python -I` process for the tests of the command line itself,
  `run_many(calls)` runs several calls in one separate process (a string hash seed of its own), `plan_args(...)`
  gives the Namespace plan.py's parser makes of a command line (to call a `cmd_*` function directly),
  `assertGolden(rel, text)` compares with `tests/golden/<rel>`; also readers for check, ready and who output and
  scratch git repositories. For the tests that close steps (`done` verifies the commit first): `scratch_history(root)`
  replays a three-commit history (`HISTORY_LOG`: c1 carries the trailer of the fixtures' step T-1, c2 and c3 that of
  T-2, every path under `src/`) into `root/repo`, its work tree checked out; `link_plan(plan, repo, {old: new})`
  points a plan copy at it (`[project] repo`, an absolute path) and swaps recorded commits in its done file;
  `HistoryCase` builds one such history per class (`cls.history`, and `cls.a`, `cls.b`, the short shas of c2 and
  c3), and `self.linked(fixture, history)` gives a linked copy whose T-1 records c1; `shared(key, build)` builds a
  scratch history once for the classes of one module. The clean environment (`clean_env`) also puts the folder of
  git's own programs (`git --exec-path`) first on `PATH`: the same git, started without a launcher such as macOS's
  `/usr/bin/git` (about 6 ms a call; the suite makes over a thousand).
- **The fixed-time hook** (for tests only): when the environment variable `PLAN_TEST_NOW` holds an ISO 8601 time
  with an offset (`2026-02-03T04:05:06+01:00`), it is the tool's clock: the events' `ts` and the change-log line's
  date. Anything else in it is a usage error (exit 2). Tests pass it per call (`self.plan(plan, ..., env={...})`;
  plantest's clean environment drops every `PLAN_*` variable of the test run itself); normal use never sets it.
- `tests/replay.py`: replays a commit log in the `@@commit` format of `tests/local/real-commits.txt` (the header of
  that file and the module's docstring describe it) into a scratch repository with one `git fast-import`: the same
  parents, paths and change kinds (A, M, D, R; invented contents that let `git diff-tree -M` find each rename), the
  original subjects, bodies and author and commit dates, a fixed test author; `replay(records, repo, branch='main')`
  returns `{original sha: replayed sha}` (a base commit stands for the parents the log does not hold), and
  `remap_recorded(plan_dir, shas)` turns the commits a plan copy records into the replayed ones.
- `test_git.py` (the git layer, the repository and its exit codes, git missing, a git call that hangs, variables that
  redirect git, the commits of a run, `log` in text and JSON with goldens, the leftover check that leaves
  `.git/index` untouched, the replay helper; a shallow clone, a detached HEAD, an ambiguous abbreviation, `[project]
  repo` in another letter case, a repository without a commit, the repository's fsmonitor, a partial clone), on one
  replayed invented history per class (a rename, a deletion, a merge, commits with and without trailers, two
  trailers in one fix commit), and `test_verify.py` (the git checks:
  defect 4, `done` refusing on `V-SHA`, `V-ANCESTOR` and `V-DEPS` and recording `V-SCOPE`, protected paths,
  `V-TRAILER` and a waiting dependency in the change-log line and the event, `none` by kind or forced, git missing,
  the events file and the fixed-time hook; `verify` per step, run and range in text and JSON with goldens, a rename
  into scope, companions, a step without `may_change`, leftovers, `--record`, three concurrent calls that leave the
  plan as it was; `check --git`; every commit in exactly one run, merges that name a step or none, an "evil" merge,
  protected paths of commits that name no step, done steps that no commit names, `done` at a merge; `[git]
  run_commits` on a branch that another plan's commits share, as `branch` and as `steps`: each run's span, a review's
  fix commit, a side line forked before an earlier run, step commits on two lines that a merge joins with its parents
  in either order, a run without commits, any other value of any type; paths with line
  breaks or bytes that are not UTF-8; a filter `git status` cannot run), on one replayed invented history per
  class, and `test_times.py` (`start`: in
  progress and its event, a no-op the second time, refused for a blocker, a waiting dependency, a done or dropped
  step, forced with its event, usage errors; `times`: events, else git, the gap that includes waiting, a shared commit,
  spans, gaps, kinds, the remaining time with a kind without reference, `--run`, `--source` without git, goldens in
  text and JSON; `start` then `done` timed by the events; the first step of a run by git, between the runs; waits
  left out, two rounds, a time of 0 minutes, runs that overlap, a start stamped after its done), on one replayed
  invented history per class, and
  `test_wait.py` (`tests-for`: the union of the tests with their steps, open steps left out unless `--all`, the
  same steps as `who`, a companion that brings its owner's tests, a path no step covers, an absolute path; `wait` and `resume`: a round trip that gives the
  step file back byte for byte, with its two events and the first line of `brief` before and after, a step in
  progress that comes back in progress, an alias, the same wait twice, the refusals, a wait set by hand, usage
  errors, `--quiet` and a bad clock; goldens of a waiting step's brief), and
  `test_history.py` (the plan history: `snapshot` without a `.git` of its own inside an outer repository with a
  staged change exits 4 and leaves the outer index as it was, `--init-repo` there, explicit paths only, a deleted
  step file, a no-op snapshot, `diff --run N` on synthetic events, `diff A B`, against the files now, `--full`, the
  JSON, a missing identity, a `.git` file or link, `vcs = "none"`; a project repository whose top is the plan folder
  (refused, its index and staged change as they were), `diff` that leaves the plan's `.git` as it was, variables and
  configuration that point git at an outer repository; and for the folder copies, links copied as links and a
  `.history` link refused), and
  `test_status.py` (`status`: the next run and what holds it back, another run with `--run`, a dependency outside the
  run, a run left with nothing open, no run at all, the actual time against the estimates, the remaining time equal to
  `times`', the last recorded verify, git only when a time needs it; `decisions`: the register and the queue, oldest
  first, ages by the clock, a waiting step held by its wait, a date that does not read; each step's commit in `run
  --json`; goldens in text and JSON; identical bytes on shuffled copies; and `status` on the replayed history of
  `test_times.py`).
- `test_config.py` (plan.toml, lookup, schema, display, the finding record), `test_mentions.py` (the decision
  register, the mention grammar, ignore directives, text fields), `test_references.py` (decision references: what
  `check` reports, the braces that are no reference, `brief` with and without `--raw`), `test_brief_size.py`
  (`brief`'s size: bytes and estimated tokens of the brief and the `also_read` files, the default and a listed
  file that is missing, UTF-8 and CRLF, `--raw`, `--quiet`, the `max_tokens` warning at and above the limit,
  bad values, and `check` reporting none), `test_blockers.py`
  (readiness, externals, gates, notes, the schedule checks, cycles, and `ready` against a brute-force definition on
  200 seeded random plans),
  `test_globs.py` (the reading of `may_change` against `git ls-files ':(glob)…'` in a scratch repository and
  against `glob.translate` on 40,000 seeded cases when Python has it, companions, the lint of the entries, `who`),
  `test_python.py` (the version gate under
  the Command Line Tools' Python 3.9 when present and older than 3.11, no API newer than 3.11 outside a feature check,
  every module name the tools use looked up by that Python 3.9, no project words in `plan.py`),
  `test_output.py` (the output contract: every read command's goldens in text and JSON, the JSON shape by the
  module's own validator, exit codes, `--strict`, `--quiet`, identical bytes across processes and across shuffled
  files and entries, natural id order), `test_graph.py` (the typed graph: defect 8, `--mermaid`, `--out`),
  `test_writes.py` (atomic writes and a crash between write and replace, read commands that write nothing, `done`'s
  rules, verified front-matter edits in every TOML form, the TOML string encoder, malformed files, and seeded property
  tests: random front matter edited to the exact expected bytes, also with a key taken out (`resume`'s edit), random
  `done` and `snapshot` sequences that keep every file parseable; `\r\n` line ends and a byte order mark),
  `test_shapes.py` (every key of a stage, a run, a decision, an external, a done entry and a step set to a value of
  each TOML type, every read command run on each, as text and JSON: no exception, a documented exit code, the JSON
  envelope; and a waiting step with its wait table of each shape, read by `brief` and `status` and resumed),
  `test_convert_notes.py`, `test_standalone.py` (`--version` and CHANGELOG.md's top entry, `init` and `check` on the new
  plan, the folder `init` takes and the ones it refuses, `doctor` on new plans: a project repository, the plan
  history, a changed copy of `plan.py`, the pins, git missing, a plan that does not load; the two examples;
  `agents-md` on a project with a copy of `plan.py`: at most 10 lines, the paths an agent types, the trailer, the
  placeholders, nothing written; the skill's front matter, three keys, its name, the links), `test_e2e.py` (a second
  project end to end, the way "Use in a new project" above tells it, every call a process of its own as
  `python3 -I tools/plan.py ...` in the project's top folder: a scratch repository with the project's copy of
  `plan.py`, `init`, `[project] repo`, one decision, five steps in two runs with `check` clean after every edit;
  `ready`, `brief`, `start`, a commit with the trailer, `tests-for`, `done`, `verify --run 1`; a commit outside the
  step's `may_change`, a warning in `done` and an error in `verify --run 1`; `times --remaining` against ratios
  computed by hand, `status`, `doctor`, `agents-md`; a step that no run lists yet); the other modules hold the defect
  tests by area.
- `tests/golden/`: expected outputs. `PLAN_UPDATE_GOLDEN=1 python3 -I -m unittest discover -s tests` rewrites them;
  a commit that changes goldens lists them in its message.
- Known defects of the baseline are tests marked `@unittest.expectedFailure`, each naming the step that fixes it;
  that step removes the marker (an unexpected success fails the suite).
- `tests/local/` (git-ignored) holds a real project's data and the tests that assert its facts (below). Without it
  those tests do not exist and `tests/test_local.py` reports one skip. Nothing from a real project is committed.
- `python3 -I tools/compare.py --old TOOL --new TOOL --plan DIR [--config FILE] [--paths FILE] [--out DIR]` runs two
  tool files side by side on one plan folder (`check`, `ready --all`, every `brief`, `run` and `who`, `graph`) and
  calls each output equal, a superset (every old line, in order) or different; its docstring has the details.

`tests/fixtures/` holds synthetic plan folders in the baseline layout, each with the `plan.toml` v1 will read:

| Fixture | Holds | Shows (baseline) |
| --- | --- | --- |
| `two-step` | a valid plan: T-1 done in done.toml, T-2 open with a kind of its own and no Unity-style fields; a two-line plan.toml | 5 errors and 5 warnings on a valid plan (v1: 0 and 0) |
| `d1` | an open decision, an open external need, a free-text need | the blocked steps are listed as READY (v1: blocked, with typed reasons) |
| `d2` | wrong values after `=`, `:`, `( )`, `„ “`, `→`; "D8 a short clip"; "LC2 Q1 b" against "Q1 a, Q2 a" | only the plain form is checked |
| `d3` | an alias equal to another decision's id; an alias used twice | no error; brief prints another decision's value |
| `d4` | done with a sha that does not exist | accepted (v1: refused, `V-SHA`, exit 3) |
| `d5` | a dependency on a dropped step (and one on a dropped step that names its replacement) | no error (v1: `E-DEP-DROPPED`; the other waits for the replacement) |
| `d6` | dependencies in a later run and later in the same run; a done step | no error (v1: `E-DEP-ORDER` twice; the done step is exempt) |
| `d7` | `Assets/**/Foo.cs` and `**/Bar.cs` | they match `Assets/BarFoo.cs` and `Lib/FooBar.cs` (v1: no, as in git) |
| `d8` | a need, file globs and tests | dangling graph edges; `graph` writes into the plan (v1: typed nodes, no dangling edge, files only with `--out`) |
| `d9` | two snapshots in one second | the second one crashes (v1: both succeed, under names of their own) |
| `d10` | single-quoted strings in a step's front matter, then `done` | the step no longer parses (v1: the two values change where they stand) |
| `minor-ids` | a mention of a step id that does not exist | not reported (v0 knew one fixed id style; v1 reports it) |
| `minor-look` | wrong values in `look`, `scenes` and `stop_rules` | only `stop_rules` is checked |
| `minor-notes` | a malformed notes.json | every command crashes (v1: only `convert/notes.py` reads it, and stops with `notes.json:<line>:<col>: ...`, exit 2) |
| `gates` | three model approvals as gates (one open), a final package step whose stage lists two approval gates, a review whose dependency waits, a build step behind the same wait; invented content | (v1) the model step and the review are READY, with the open gate and the note listed; the package waits for its dependencies only |
| `globs` | `may_change` entries in every form check reports, six it accepts, and `[git] companions` | (v1) 12 errors: `E-GLOB-SEGMENT` 4, `E-GLOB-BAREDIR` 1, `E-GLOB-SYNTAX` 7 |
| `rich-sample` | five steps, eight decisions, one stage, project fields, a numbered-sections file, scanned files, a brief preamble; invented content | a valid plan (0 errors, 0 warnings) for goldens |
| `git-link` | two runs of five steps and a done entry, commits recorded as invented shas, `repo = "../repo"`; the tests replay an invented log next to it | (v1) `log`: trailers, recorded commits, a merge, a fix commit for two steps, the commits of each run |
| `times` | three runs: a done entry without kind and hours on the log's root commit, done steps of four kinds with different estimates, a docs step done without a commit, an `events.jsonl` with synthetic start and done events (and a start of the step in progress), an open run with a kind no done step has; the tests replay an invented log over three days | (v1) `start`, and `times` by events, by git and both |
| `status` | four runs in two stages: two done runs and a done step timed by events (`events.jsonl`, with two `verify` events), a next run with a ready step behind an open gate, a step named by an open decision, one in progress, one that waits on that decision, one that needs an open start external and depends on the waiting one, a review; a second stage that needs an open start external, with a step that depends on the next run and one of a kind no done step has; a register with an alias, a replaced decision and two open ones | (v1) `status` and `decisions` without git |
| `verify` | two runs: a done entry without `may_change`, a step whose commit adds a file and a folder with their sidecars, one whose commit renames a file into its scope, one whose commit has no trailer, touches a protected path and adds a file outside its scope, an open step behind it, a waiting step, a review that proceeds past it, a docs step that may close without a commit; `[git] companions` and `protected`; the tests replay an invented log (with a commit that names no step and a side line the branch does not reach) | (v1) the git checks of `done`, `verify` and `check --git` |
| `refs` | decision references (`{D8}`, an alias, a replaced, an open and a not-ours decision, an unknown name) in a step's text, a stop rule and a scanned file; braces that are no reference (`${D8}`, `{path}`, an inline table, JSON, `{{D8}}`, `\{D8}`); ignore directives; invented content | (v1) `check`: 3 errors and 2 warnings; the goldens of `brief` with and without `--raw` |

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
(`test_*.py`), which assert the real plan's facts, and their goldens in `tests/local/golden/` (which
`PLAN_UPDATE_GOLDEN=1` rewrites, as it does the tracked ones); one of them reads the tool repository's tracked files
and commit messages (git read-only) and fails on any hex token that abbreviates a real commit, which no word list
catches. In `tests/plantest.py`: the paths
(`REAL_PLAN`, `REAL_COMMITS`, `RUN_SCRIPTS`, `V0_PY`, `V0_GOLDEN`, `REAL_TOML`, `REAL_EXPECTED`),
`requires_local(name, ...)` (skip unless those parts exist), `read_goldens()` and `load_module(path)`. v0 makes its
goldens in one process (`run_tool` in `fill_local.py`: the plan is loaded once for the read commands); they equal
separate command-line runs. Never run a writing command on `real-plan/`: use a temporary copy.

## Not in v1

Left out on purpose, until a project shows the need:

- No Claude Code hooks (a scope guard on writes, a status at session start, a Stop or SubagentStop gate) and no git
  commit-msg or pre-commit hooks: the git checks (`done`, `verify`) find out-of-scope changes after the fact, and
  `--no-verify` would bypass a git hook anyway.
- No MCP server: agents call `plan.py` on the command line, and `agents-md` and `skill/SKILL.md` tell them how.
- One plan per plan folder; no automatic status across several plans (`externals.toml` records what another plan
  delivers).
- No claims, leases or plan-wide lock, and no report of which steps could run in parallel: the runs are sequential.
- No binding of test results to the committed tree, no decision stamps (steps marked suspect when a decision
  changes), no split of `rules.md` by step, and no forecast (P50/P85 per step and run): the remaining time comes from
  the kinds' median ratios.
- No `[steps]` rule for kinds that need tests (an open step of such a kind with `tests = []`); `need_may_change` covers
  `may_change`.
- No `restore` command (git restores a `nested-git` plan history), no `project-git` history backend, no `affects
  <path>`, no step templates, no adapters for other agent CLIs, and no zipapp: the tool stays one file.

## Licence

MIT; see [LICENSE](LICENSE).
