# plantool

A plan checker and progress tool for agent-built projects: one Python file, `plan.py` (standard library only), plus
one `plan.toml` per project. It checks a plan of small step files against its decisions, file scopes, references and
schedule, says what is ready and why, and verifies "done" against git.

## Before any work
If the git-ignored `handoff/` folder exists, read `handoff/RULES.md` and `handoff/START.md` first; they win over this
file.

## Engineering rules
- Python >= 3.11, standard library only; `plan.py` must also compile under Python 3.9, so its version gate can print
  a clear error. No pip, no third-party packages, no network access from the tool or its tests.
- Run as `python3 -I`. Tests: `python3 -I -m unittest discover -s tests`, green before every commit, under 60 s.
- One commit per step, explicit paths only (never `git add -A` or `git add .`), English commit messages.
- Nothing from the projects that use the tool goes into tracked files: no names, paths, data or wording. Real project
  data lives only in git-ignored folders (`tests/local/`, `handoff/`).
- Read commands never write; every write is atomic (temporary file, then `os.replace`).
