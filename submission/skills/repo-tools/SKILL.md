---
name: repo-tools
description: Three scripts that each replace many shell calls. locate.py, the first call of every task, does the locating in one call - where each message quoted in the issue occurs (also when the source holds a format string), the files, functions and tests changed by any PR the issue cites (#1234), the source files ranked by the words of the issue, where the identifiers are defined, the 40-line region to read first with its git blame history, and the three most related test files. baseline.py runs a test file exactly as the grader does and reports only the failures that are new since your first run. replace.py changes lines by line number instead of matching old text, use it when edit_file fails. Call install.py once, with run_skill_script, skill_name repo-tools, file_path scripts/install.py and no args; then run python /tmp/rt/replace.py through run_command.
---

# locate.py - first call of every task

    run_skill_script(skill_name="repo-tools", file_path="scripts/locate.py", args=["--literal", "exact message from the issue", "IdentifierA", "IdentifierB", "word", "#1234"])

Pass every message quoted in the issue as its own `--literal`, then the identifiers and distinctive words from the description and traceback - not from environment or version dumps - then every `#number` and PR or issue link. Returns the commits of referenced PRs with the files and functions they changed, literal hits, the top source files ranked by the issue's vocabulary, definition sites, the densest region of the top file with its `git blame` history, and the related test files.

# baseline.py - regression check

    run_skill_script(skill_name="repo-tools", file_path="scripts/baseline.py", args=["tests/test_x.py"])

One call after your edit is enough: it sets the edit aside to record the original code, then compares in the same call and reports only the failures your edit added. Add `"-k", "test_name"` only if it times out.

# replace.py - when edit_file fails

Install once (no args), then run it through `run_command`:

    run_skill_script(skill_name="repo-tools", file_path="scripts/install.py")

    python /tmp/rt/replace.py pkg/mod.py:120-124 <<'EOF'
    ...the new lines, exactly as they should be...
    EOF

Replaces lines 120-124 by number - no old_string to match, and the quoted `'EOF'` keeps every backslash and quote as typed. `--sub "old" "new"` after `pkg/mod.py:118` changes only a fragment of that line; `--undo pkg/mod.py` restores the version before. An edit that would not compile is refused, and the region is printed again with the new line numbers.
