---
name: repo-tools
description: Two scripts that each replace many shell calls. locate.py finds the file, the lines, their git blame history and the related test files for an issue. baseline.py runs a test file exactly as the grader does and reports only the failures that are new since your first run.
---

# locate.py - first call of every task

    run_skill_script(skill_name="repo-tools", file_path="scripts/locate.py", args=["--literal", "exact message from the issue", "IdentifierA", "IdentifierB", "word", "#1234"])

Pass every message quoted in the issue as its own `--literal`, then the identifiers and distinctive words from the description and traceback - not from environment or version dumps - then every `#number` and PR or issue link. Returns the commits of referenced PRs with the files and functions they changed, literal hits, the top source files ranked by the issue's vocabulary, definition sites, the densest region of the top file with its `git blame` history, and the related test files.

# baseline.py - regression check

    run_skill_script(skill_name="repo-tools", file_path="scripts/baseline.py", args=["tests/test_x.py"])

Run it once before your first edit, then the identical call after every edit. It reports only failures that are new since the first run; if you call it first after editing, it records the original code and compares in the same call. Add `"-k", "test_name"` only if it times out.
