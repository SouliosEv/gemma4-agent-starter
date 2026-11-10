---
name: repo-tools
description: Six scripts that each replace many shell calls - locate.py finds the file, the lines (and prints their code), their git blame history and the related test files for an issue; show.py prints several code ranges, definitions and text searches in one call; probe.py prints runtime values at a line while a script runs; replace.py replaces lines by number; baseline.py runs a test file exactly as the grader does and reports only the failures that are new; ready.py is the final check before submit_patch. Install them once with scripts/install.py (no args), then run them with run_command.
---

# Install - the only run_skill_script call

    run_skill_script(skill_name="repo-tools", file_path="scripts/install.py")

No other argument. It copies the scripts to /tmp/rt. From then on run them with `run_command`, never with `run_skill_script`.

# locate.py - right after the install

    python /tmp/rt/locate.py --literal "exact message from the issue" "IdentifierA" "IdentifierB" "word" "#1234"

After `--literal` comes a message quoted in the issue (a second one after a second `--literal`; one that contains double quotes goes in single quotes). Then the identifiers and distinctive words from the description and traceback - not from environment or version dumps - plus every `#number` and PR or issue link, each in double quotes. Returns the commits of referenced PRs with the files and functions they changed, literal hits, the top source files ranked by the issue's vocabulary, definition sites, the densest region of the top file with its `git blame` history and its code, and the related test files.

# show.py - read several things in one call

    python /tmp/rt/show.py "tests/test_mod.py:30-70" "pkg/mod.py:200-240" "function_name" "grep:exact text"

Up to six items: `path:START-END` (numbered lines), `path:LINE` (40 lines from there), `path` (its first 60 lines), `grep:TEXT` (where the exact text occurs in .py files, 20 hits), a bare function or class name (where it is defined, with its whole body). They share one output fairly, and anything that did not fit is named so you can ask for it.

# probe.py - runtime values at a line

    python /tmp/rt/probe.py build/repro.py pkg/mod.py:120 "obj.attr" "len(items)"

Runs the script and, each time execution reaches that line, prints the expressions evaluated there, and for an object its attributes two levels deep (no expressions: the local variables). If the line never runs, it lists the lines of that file that did. Use it instead of rebuilding objects in scratch scripts or adding print() to the source.

# replace.py - change lines by number

    python /tmp/rt/replace.py pkg/mod.py:120-124 <<'EOF'
    ...the new lines...
    EOF

Replaces lines 120-124 with the text between the EOF markers (`pkg/mod.py:120` for one line, `--delete` to remove them). No old text to match, and the quoted 'EOF' keeps backslashes and quotes exactly. Prints the old lines and the region with fresh line numbers, refuses an edit that would not compile, and `--undo pkg/mod.py` restores the version before. `--sub "old fragment" "new fragment"` instead of the heredoc changes just that fragment inside the given lines - pick a fragment without backslashes, since tool output shows every backslash doubled.

# baseline.py - regression check

    python /tmp/rt/baseline.py tests/test_x.py

One call after your edit is enough: it sets the edit aside to record the original code, then compares in the same call and reports only the failures your edit added. Add `-k test_name` only if it times out.

# ready.py - the last call before submit_patch

    python /tmp/rt/ready.py

No arguments. Prints a verdict first - whether every changed file compiles and imports, and whether the related tests (the ones you checked with baseline.py, or the test file of the changed module) show new failures against the original code - then an estimate of the patch's chance from earlier runs, then `git status --short` and the diff. It replaces `git status --short && git diff`. Act on the verdict: BROKEN or REGRESSIONS means fix and run it again; READY means call submit_patch.
