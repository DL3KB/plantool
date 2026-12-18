+++
id = "PACK"
title = "The package"
stage = "S2"
run = 3
kind = "package"
status = "open"
commit = ""
hours = [1.0, 2.0]
depends_on = ["T-2", "REV-1"]
needs = []
decisions = []
may_change = ["src/lanterns/**"]
tests = []
stop_rules = []
+++
Builds the one package after the lanterns. Installing it waits for the checklist, measuring it for the
developer's go: both are gates, listed here, and neither holds back the build.
