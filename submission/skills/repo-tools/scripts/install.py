"""Copy this skill's scripts to /tmp/rt so they run through run_command from then on.

Usage: run_skill_script(skill_name="repo-tools", file_path="scripts/install.py")  - no args.

Why (k21): run_skill_script is the only tool whose calls go wrong in ways that cost a task.
  - The model closes file_path with a backtick ('scripts/show.py`,skill_name:'), which swallows
    the next argument; ADK answers "Argument 'skill_name' is required" and the model repeats
    the identical call (103 of 121 skill calls in the k21 smoke run, 60 in one task, which
    used up its 80 turns). Across all our runs, 2927 run_command calls held a .py path and
    none slipped.
  - A list-form args element without string delimiters that holds ']' (Json[list[str]])
    sends vLLM 0.19.1's gemma4 parser into an endless loop that freezes the server for the
    rest of the run. run_command takes one string, so it cannot reach that parser.
This call has no args at all, so it is the only skill call left.

ADK's wrapper writes every script of the skill into a temporary directory and runs this one
from there (runpy, cwd = that directory), so this file's siblings are the other scripts.
"""
from __future__ import annotations

import os
import shutil
import sys

DEST = "/tmp/rt" if os.name != "nt" else os.path.join(os.environ.get("TEMP", "."), "rt")
SCRIPTS = ("locate.py", "show.py", "baseline.py")


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        os.makedirs(DEST, exist_ok=True)
        copied = []
        for name in SCRIPTS:
            src = os.path.join(here, name)
            if os.path.isfile(src):
                shutil.copyfile(src, os.path.join(DEST, name))
                copied.append(name)
    except OSError as e:
        print("install: could not write %s (%s). Do the scripts' job by hand: git grep -nF, "
              "git grep -c -w, read_file, git blame -L." % (DEST, e))
        return 0
    missing = [n for n in SCRIPTS if n not in copied]
    print("Installed %s in %s.%s" % (", ".join(copied), DEST,
                                     (" Missing: %s." % ", ".join(missing)) if missing else ""))
    print("From now on run them with run_command, never with run_skill_script:")
    print('  python %s/locate.py --literal "exact message" "IdentA" "IdentB" "#1234"' % DEST)
    print('  python %s/show.py "pkg/mod.py:120-160" "tests/test_mod.py:30-70" "grep:exact text"'
          % DEST)
    print("  python %s/baseline.py tests/test_x.py" % DEST)
    return 0


if __name__ == "__main__":
    sys.exit(main())
