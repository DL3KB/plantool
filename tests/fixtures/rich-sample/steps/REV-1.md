+++
id = "REV-1"
title = "Run 1 review and fix"
stage = "A"
run = 1
kind = "review"
status = "done"
commit = "9e8d7c6"
hours = [1.0, 1.5]
depends_on = ["T-1", "T-2"]
needs = []
decisions = []
own_calls = []
merged_notes = []
scenes = "none"
may_change = ["Assets/Beacon/**", "Assets/Scenes/Harbor.unity"]
tests = ["all EditMode tests", "all PlayMode tests"]
playmode = true
stop_rules = ["Stop if a lens finds a question only the developer can answer."]
+++
## What to do
Three read-only lenses (behaviour, tests, scope), then one fix commit.

## Change log
- 2026-01-08: done at 9e8d7c6
