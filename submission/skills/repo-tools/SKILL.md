---
name: repo-tools
description: >-
  Two scripts that each replace many shell calls. Run them directly with run_skill_script, no
  load_skill needed.
  locate.py, your first call: run_skill_script with skill_name repo-tools, file_path
  scripts/locate.py and args: --literal, the exact message quoted in the issue, then the
  identifiers and distinctive words of the issue, then every #1234 it cites. In one call it
  returns where each quoted message occurs, what a cited PR changed, the source files ranked by
  the words of the issue, where the identifiers are defined, the region to read first with its git
  blame history, and the most related test files.
  baseline.py, after your edit: run_skill_script with skill_name repo-tools, file_path
  scripts/baseline.py and args: the test file, for example tests/test_x.py. It runs that file as
  the grader does and reports only the failures your edit added.
  If a script errors or its answer does not fit the issue, continue with your own grep and
  read_file.
---

# locate.py - first call of every task

    run_skill_script(skill_name="repo-tools", file_path="scripts/locate.py", args=["--literal", "exact message from the issue", "IdentifierA", "IdentifierB", "word", "#1234"])

Pass every message quoted in the issue as its own `--literal`, then the identifiers and distinctive words from the description and traceback - not from environment or version dumps - then every `#number` and PR or issue link. Returns the commits of referenced PRs with the files and functions they changed, literal hits, the top source files ranked by the issue's vocabulary, definition sites, the densest region of the top file with its `git blame` history, and the related test files.

# baseline.py - regression check

    run_skill_script(skill_name="repo-tools", file_path="scripts/baseline.py", args=["tests/test_x.py"])

One call after your edit is enough: it sets the edit aside to record the original code, then compares in the same call and reports only the failures your edit added. Add `"-k", "test_name"` only if it times out.
