+++
id = "REV-1"
title = "Run 2 review and fix"
stage = "S1"
run = 2
kind = "review"
status = "open"
commit = ""
hours = [1.0, 2.0]
depends_on = ["T-3", "T-4"]
needs = []
decisions = []
may_change = ["src/lanterns/**"]
tests = []
stop_rules = []
+++
Reviews run 2. T-3 waits for an answer; the review goes ahead and leaves T-3 to the next run.
