+++
id = "REV-1"
title = "Run 2 review"
stage = "S1"
run = 2
kind = "review"
status = "open"
commit = ""
hours = [0.5, 1.0]
depends_on = ["T-5"]
needs = []
decisions = []
may_change = ["src/**"]
tests = []
stop_rules = []
+++
Reviews run 2 and fixes what it finds; it proceeds past the waiting T-5.
