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

# What the model types. The local subprocess sandbox rewrites /tmp in COMMAND STRINGS to its own
# tmp dir (swegemma/sandbox/subprocess.py:442) and exports that dir as TMPDIR, while a path
# inside this Python code is not rewritten - the first lab run installed to the real /tmp/rt
# and every `python /tmp/rt/...` then looked in /tmp/swegemma_sandbox_<id>/tmp/rt. A Docker
# sandbox leaves TMPDIR unset and uses /tmp. So install to both when they differ.
SHOWN = "/tmp/rt"
if os.name == "nt":
    TARGETS = [os.path.join(os.environ.get("TEMP", "."), "rt")]
    SHOWN = TARGETS[0]
else:
    TARGETS = [os.path.join(os.environ.get("TMPDIR") or "/tmp", "rt")]
    if os.path.realpath(TARGETS[0]) != os.path.realpath("/tmp/rt"):
        TARGETS.append("/tmp/rt")
# ready.py imports baseline.py and reads ready_model.json, so all three land in the same dir.
SCRIPTS = ("locate.py", "show.py", "probe.py", "replace.py", "baseline.py", "ready.py", "ready_model.json")


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    copied, errors = set(), []
    for dest in TARGETS:
        try:
            os.makedirs(dest, exist_ok=True)
            for name in SCRIPTS:
                src = os.path.join(here, name)
                if os.path.isfile(src):
                    shutil.copyfile(src, os.path.join(dest, name))
                    copied.add(name)
        except OSError as e:
            errors.append("%s: %s" % (dest, e))
    if not copied:
        print("install: could not write the scripts (%s). Do their job by hand: git grep -nF, "
              "git grep -c -w, read_file, git blame -L." % "; ".join(errors))
        return 0
    missing = [n for n in SCRIPTS if n not in copied]
    print("Installed %s in %s.%s" % (", ".join(n for n in SCRIPTS if n in copied and n.endswith(".py")), SHOWN,
                                     (" Missing: %s." % ", ".join(missing)) if missing else ""))
    DEST = SHOWN
    print("From now on run them with run_command, never with run_skill_script:")
    print('  python %s/locate.py --literal "exact message" "IdentA" "IdentB" "#1234"' % DEST)
    print('  python %s/show.py "pkg/mod.py:120-160" "tests/test_mod.py:30-70" "grep:exact text"'
          % DEST)
    print('  python %s/probe.py build/repro.py pkg/mod.py:120 "obj.attr"   (runtime values at a line)' % DEST)
    print("  python %s/replace.py pkg/mod.py:120-124 <<'EOF' ... EOF   (replace lines by number)" % DEST)
    print("  python %s/baseline.py tests/test_x.py" % DEST)
    print("  python %s/ready.py   (before submit_patch: status + diff, compiles, imports, related tests)" % DEST)
    return 0


if __name__ == "__main__":
    sys.exit(main())
