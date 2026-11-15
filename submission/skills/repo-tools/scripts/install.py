"""Copy locate.py, replace.py and baseline.py to /tmp/rt. Call once, with no args:

    run_skill_script(skill_name="repo-tools", file_path="scripts/install.py")

Then run them with run_command, for example: python /tmp/rt/replace.py FILE:START-END
"""
from __future__ import annotations

import os
import shutil
import sys

SHOWN = "/tmp/rt"
if os.name == "nt":
    TARGETS = [os.path.join(os.environ.get("TEMP", "."), "rt")]
    SHOWN = TARGETS[0]
else:
    TARGETS = [os.path.join(os.environ.get("TMPDIR") or "/tmp", "rt")]
    if os.path.realpath(TARGETS[0]) != os.path.realpath("/tmp/rt"):
        TARGETS.append("/tmp/rt")
SCRIPTS = ("locate.py", "replace.py", "baseline.py")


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
    print("Installed %s in %s.%s" % (", ".join(n for n in SCRIPTS if n in copied), SHOWN,
                                     (" Missing: %s." % ", ".join(missing)) if missing else ""))
    DEST = SHOWN
    print("From now on run them with run_command, never with run_skill_script:")
    print('  python %s/locate.py --literal "exact message" "IdentA" "IdentB" "#1234"' % DEST)
    print("  python %s/replace.py pkg/mod.py:120-124 <<'EOF' ... EOF   (replace lines by number, no old_string)" % DEST)
    print("  python %s/baseline.py tests/test_x.py" % DEST)
    return 0


if __name__ == "__main__":
    sys.exit(main())
