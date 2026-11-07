---
name: repo-tools
description: Three scripts that each replace many shell calls. locate.py finds the file, the lines (and prints their code), their git blame history and the related test files for an issue. show.py prints several code ranges and text searches in one call. baseline.py runs a test file exactly as the grader does and reports only the failures that are new since your first run. Always pass args as an object.
---

Always give `args` as an object `{"key": "value"}` exactly as in the examples, never as a list.

# locate.py - first call of every task

    run_skill_script(skill_name="repo-tools", file_path="scripts/locate.py", args={"literal": "exact message from the issue", "words": "IdentifierA IdentifierB word #1234"})

`literal` is a message quoted in the issue (a second one goes in `literal2`). `words` holds the identifiers and distinctive words from the description and traceback - not from environment or version dumps - plus every `#number` and PR or issue link, separated by spaces; write type names without brackets (`Json list`). Returns the commits of referenced PRs with the files and functions they changed, literal hits, the top source files ranked by the issue's vocabulary, definition sites, the densest region of the top file with its `git blame` history and its code, and the related test files.

# show.py - read several things in one call

    run_skill_script(skill_name="repo-tools", file_path="scripts/show.py", args={"1": "tests/test_mod.py:30-70", "2": "pkg/mod.py:200-240", "3": "grep:exact text"})

Up to six items, keyed 1 to 6: `path:START-END` (numbered lines), `path:LINE` (40 lines from there), `path` (its first 60 lines), `grep:TEXT` (where the exact text occurs in .py files, 20 hits). They share one output fairly, and anything that did not fit is named so you can ask for it.

# baseline.py - regression check

    run_skill_script(skill_name="repo-tools", file_path="scripts/baseline.py", args={"file": "tests/test_x.py"})

One call after your edit is enough: it sets the edit aside to record the original code, then compares in the same call and reports only the failures your edit added. Add `"k": "test_name"` only if it times out.
