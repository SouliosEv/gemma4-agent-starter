"""Edit lines of a file by line number.

    python /tmp/rt/replace.py FILE:START-END                print those lines with their numbers
    python /tmp/rt/replace.py FILE:START-END <<'EOF'        replace them with the lines up to EOF
    python /tmp/rt/replace.py FILE:LINE --sub "old" "new"   change a fragment inside that line
    python /tmp/rt/replace.py FILE:START-END --delete       delete the lines
    python /tmp/rt/replace.py --undo FILE                   restore the version before the last replace

An edit that would not compile is refused and the file stays as it was.
"""
from __future__ import annotations

import os
import re
import sys

CONTEXT = 3
MAX_SHOW = 60
TOTAL = 4500


def _find_root():
    """The repository root: /workspace, or the directory the command started in."""
    for cand in (os.environ.get("SKILL_ROOT"), "/workspace", os.environ.get("PWD"), os.getcwd()):
        if cand and os.path.isdir(os.path.join(cand, ".git")):
            return cand
    return os.getcwd()


ROOT = _find_root()
TMP = (os.environ.get("TMPDIR") or "/tmp") if os.name != "nt" else os.environ.get("TEMP", ".")
VIEW_MAX = 100
USAGE = ("replace: python /tmp/rt/replace.py FILE:START-END   (shows the lines with numbers)\n"
         "  or: python /tmp/rt/replace.py FILE:START-END <<'EOF'\n"
         "new lines\n"
         "EOF\n"
         "  or: python /tmp/rt/replace.py FILE:LINE --sub \"old fragment\" \"new fragment\"\n"
         "  (FILE:LINE for one line; --undo FILE restores the version before the last replace)")
TARGET = re.compile(r"^(?P<path>.+?):(?P<a>\d+)(?:-(?P<b>\d+))?$")


def resolve(path: str) -> str | None:
    path = path.strip().strip("\"'`")
    if path.startswith("/workspace/"):
        path = path[len("/workspace/"):]
    full = os.path.realpath(os.path.join(ROOT, path))
    root = os.path.realpath(ROOT)
    if full != root and not full.startswith(root + os.sep):
        return None
    return full


def backup_path(full: str) -> str:
    import hashlib
    return os.path.join(TMP, "_replace_undo_%s" % hashlib.sha1(full.encode()).hexdigest()[:12])


def numbered(lines: list[str], first: int, last: int) -> list[str]:
    first, last = max(1, first), min(len(lines), last)
    return ["%6d  %s" % (i, lines[i - 1].rstrip("\n")[:200]) for i in range(first, last + 1)]


def compile_error(full: str, text: str) -> str:
    if not full.endswith(".py"):
        return ""
    try:
        compile(text, full, "exec")
    except SyntaxError as e:
        return "SyntaxError at line %s: %s%s" % (e.lineno, e.msg,
                                                 ("\n      " + e.text.rstrip()) if e.text else "")
    return ""


def undo(path: str) -> int:
    full = resolve(path)
    if full is None or not os.path.isfile(full):
        print("replace --undo: no file %s" % path)
        return 0
    bak = backup_path(full)
    if not os.path.isfile(bak):
        print("replace --undo: nothing to undo for %s" % path)
        return 0
    with open(bak, encoding="utf-8", newline="") as fh:
        old = fh.read()
    with open(full, "w", encoding="utf-8", newline="") as fh:
        fh.write(old)
    os.remove(bak)
    print("UNDONE: %s is back to the version before the last replace." % path)
    return 0


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["--undo"] and len(args) == 2:
        return undo(args[1])
    delete = "--delete" in args
    args = [x for x in args if x != "--delete"]
    sub = None
    if "--sub" in args:
        i = args.index("--sub")
        if len(args) < i + 3 or not args[i + 1]:
            print("replace: --sub needs two texts: --sub \"old fragment\" \"new fragment\"\n" + USAGE)
            return 0
        sub = (args[i + 1], args[i + 2])
        args = args[:i] + args[i + 3:]
    if len(args) != 1 or not TARGET.match(args[0].strip()):
        print(USAGE)
        return 0
    m = TARGET.match(args[0].strip())
    path = m.group("path")
    a = int(m.group("a"))
    b = int(m.group("b") or a)
    if b < a:
        a, b = b, a
    full = resolve(path)
    if full is None or not os.path.isfile(full):
        print("replace: no such file %s" % path)
        return 0
    with open(full, encoding="utf-8", newline="") as fh:
        original = fh.read()
    lines = original.splitlines(keepends=True)
    n = len(lines)
    if a < 1 or a > n + 1 or b > n:
        print("replace: %s has %d lines; %d-%d is outside it" % (path, n, a, b))
        return 0
    if sub is not None:
        old_frag, new_frag = sub
        block = "".join(lines[a - 1:b])
        hits = block.count(old_frag)
        if hits != 1:
            why = ("not found" if not hits else
                   "found %d times - give a longer fragment or a narrower line range" % hits)
            print("replace --sub: %r %s in %s:%d-%d; nothing changed. The lines as they are "
                  "in the file:" % (old_frag, why, path, a, b))
            for i in range(a, b + 1):
                row = "%6d  %s" % (i, lines[i - 1].rstrip("\r\n")[:200])
                nb = lines[i - 1].count("\\")
                print(row + ("    <- %d backslash character(s) in the file" % nb if nb else ""))
            print("Pick a fragment without backslashes or quotes, e.g. the words just before or "
                  "after the place to change.")
            return 0
        new_text = block.replace(old_frag, new_frag, 1)
        if not new_text:
            delete = True
    else:
        new_text = "" if delete or sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    if not new_text and not delete:
        last = min(b, a + VIEW_MAX - 1)
        print("%s:%d-%d (of %d lines) - nothing changed" % (path, a, last, n))
        for i in range(a, last + 1):
            print("%6d  %s" % (i, lines[i - 1].rstrip("\r\n")))
        if last < b:
            print("... cut at %d lines; ask for %s:%d-%d for the rest" % (VIEW_MAX, path, last + 1, b))
        print("To replace lines %d-%d: python /tmp/rt/replace.py %s:%d-%d <<'EOF' then the new "
              "lines, then EOF on its own line." % (a, last, path, a, last))
        return 0
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    if new_text and not new_text.endswith("\n"):
        new_text += "\n"
    new_lines = new_text.splitlines(keepends=True)
    if eol == "\r\n":
        new_lines = [l.rstrip("\r\n") + "\r\n" for l in new_lines]
    old_block = lines[a - 1:b]
    if lines and b == n and not lines[-1].endswith(("\n", "\r\n")) and new_lines:
        new_lines[-1] = new_lines[-1].rstrip("\r\n")
    updated_lines = lines[:a - 1] + new_lines + lines[b:]
    updated = "".join(updated_lines)
    if updated == original:
        print("replace: the new text is identical to lines %d-%d; nothing changed" % (a, b))
        return 0
    err = compile_error(full, updated)
    if err:
        print("NOT APPLIED - %s would no longer compile, so it was left as it was.\n  %s\n"
              "Lines %d-%d are still:" % (path, err, a, b))
        print("\n".join(numbered(lines, a, b)))
        return 0
    with open(backup_path(full), "w", encoding="utf-8", newline="") as fh:
        fh.write(original)
    with open(full, "w", encoding="utf-8", newline="") as fh:
        fh.write(updated)

    out = ["REPLACED %s:%d-%d (%d line(s)) with %d line(s)." % (path, a, b, len(old_block),
                                                                 len(new_lines))]
    out.append("--- old")
    out.extend("        %s" % l.rstrip("\r\n")[:200] for l in old_block[:MAX_SHOW // 2])
    if len(old_block) > MAX_SHOW // 2:
        out.append("        ... (%d more old lines)" % (len(old_block) - MAX_SHOW // 2))
    end_new = a + len(new_lines) - 1
    shift = len(new_lines) - len(old_block)
    out.append("--- now (fresh line numbers%s)" % (
        "" if not shift else "; every line below moved by %+d" % shift))
    region = numbered(updated_lines, a - CONTEXT, min(end_new + CONTEXT, a - CONTEXT + MAX_SHOW))
    out.extend(region)
    out.append("Undo with: python /tmp/rt/replace.py --undo %s" % path)
    text = "\n".join(out)
    print(text if len(text) <= TOTAL else text[:TOTAL] + "\n[... cut]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
