"""Show runtime values at a source line while a script runs - without editing the source.

Usage (installed to /tmp/rt by install.py, run with run_command):
    python /tmp/rt/probe.py build/repro.py pkg/mod.py:733 "field.field_info" "len(values)"

Runs SCRIPT (a .py file, usually your reproduction) and, every time execution reaches
FILE:LINE, prints each EXPRESSION evaluated in that frame (its repr, shortened). With no
expressions it prints the frame's local variables. The first few hits are shown in full and the
rest counted. If the line never runs, it says which lines of FILE did run, so you can pick one
that does. The script's own output and any exception follow, shortened.

Why (k21 lab, fastapi_14616): the model rebuilt the objects it wanted to understand in little
scratch scripts, got answers that contradicted the real run, and spent its budget on them - or
put print() calls into the source, which then landed in the patch. The decisive fact (at the
failing line `field.field_info.annotation` was list[str] and Json sat in .metadata) was one look
at the real frame away.
"""
from __future__ import annotations

import contextlib
import inspect
import io
import os
import runpy
import sys
import threading
import traceback


def _find_root():
    """/workspace in the scorer's container; otherwise the directory the command started in."""
    for cand in (os.environ.get("SKILL_ROOT"), "/workspace", os.environ.get("PWD"), os.getcwd()):
        if cand and os.path.isdir(os.path.join(cand, ".git")):
            return cand
    return os.getcwd()


ROOT = _find_root()
SHOW_HITS = 3          # hits printed in full
VALUE_WIDTH = 400      # characters per value
SCRIPT_TAIL = 1200     # characters of the script's own output kept
TOTAL = 4800           # the harness keeps 5000 characters of a call's output
USAGE = ('probe: python /tmp/rt/probe.py SCRIPT.py FILE:LINE ["expression" ...]\n'
         '  e.g. python /tmp/rt/probe.py build/repro.py pkg/mod.py:120 "obj.attr" "len(items)"')


def short(value: object) -> str:
    try:
        text = repr(value)
    except Exception as e:                      # a broken __repr__ must not stop the probe
        text = "<repr failed: %s>" % e
    text = text.replace("\n", "\\n")
    return text if len(text) <= VALUE_WIDTH else text[:VALUE_WIDTH] + "...(%d chars)" % len(text)


SIMPLE = (str, bytes, int, float, complex, bool, type(None), list, tuple, dict, set, frozenset)
ATTRS_PER_OBJECT = 14
ATTR_WIDTH = 150


def _attr_names(value: object) -> list[str]:
    """Public data attributes: dataclass fields, instance __dict__, then __slots__ along the MRO."""
    names: list[str] = []
    fields = getattr(type(value), "__dataclass_fields__", None)
    if isinstance(fields, dict):
        names.extend(fields)
    names.extend(getattr(value, "__dict__", {}) or {})
    for cls in type(value).__mro__:
        slots = cls.__dict__.get("__slots__", ())
        names.extend([slots] if isinstance(slots, str) else list(slots))
    seen, out = set(), []
    for n in names:
        if isinstance(n, str) and not n.startswith("_") and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def expand(value: object, depth: int = 2, indent: str = "      ") -> list[str]:
    """The attributes of an object, `depth` levels deep, skipping None and empty values.

    Lab try 7 (fastapi_14616): asking for `field` printed `ModelField(field_info=Form(...))`,
    whose repr hides .annotation and .metadata, and three more probe calls went into fetching
    them one by one - the answer came at call 32 of 33."""
    if depth <= 0 or isinstance(value, SIMPLE) or callable(value) or isinstance(value, type):
        return []
    rows = []
    for name in _attr_names(value)[:ATTRS_PER_OBJECT * 2]:
        try:
            v = getattr(value, name)
        except Exception:
            continue
        # Skip methods and empty or placeholder values - but not types: list[str] is callable too,
        # and an annotation is exactly what a probe is often for.
        if v is None or (isinstance(v, (str, bytes, list, tuple, dict, set, frozenset)) and not v) \
                or inspect.isroutine(v) or "Undefined" in type(v).__name__:
            continue
        text = short(v)
        rows.append("%s.%s = %s" % (indent, name, text if len(text) <= ATTR_WIDTH
                                    else text[:ATTR_WIDTH] + "..."))
        rows.extend(expand(v, depth - 1, indent + "    "))
        if len(rows) >= ATTRS_PER_OBJECT * 3:
            break
    return rows


def ranges(lines: set[int]) -> str:
    out, run = [], []
    for n in sorted(lines):
        if run and n != run[-1] + 1:
            out.append(run)
            run = []
        run.append(n)
    if run:
        out.append(run)
    return ", ".join(str(r[0]) if len(r) == 1 else "%d-%d" % (r[0], r[-1]) for r in out[:30])


def main() -> int:
    args = sys.argv[1:]
    if len(args) < 2 or ":" not in args[1]:
        print(USAGE)
        return 0
    script, target, exprs = args[0], args[1], args[2:]
    tfile, _, tline = target.rpartition(":")
    if not tline.isdigit():
        print("probe: %r is not FILE:LINE\n%s" % (target, USAGE))
        return 0
    line = int(tline)
    script_path = os.path.realpath(os.path.join(ROOT, script))
    target_path = os.path.realpath(os.path.join(ROOT, tfile))
    if not os.path.isfile(script_path):
        print("probe: no script %s - write the reproduction first (e.g. build/repro.py)" % script)
        return 0
    if not os.path.isfile(target_path):
        print("probe: no file %s" % tfile)
        return 0

    hits, results, ran = [0], [], set()

    def local_trace(frame, event, arg):
        if event == "line":
            if frame.f_code.co_name != "<module>":      # import-time lines say nothing useful
                ran.add(frame.f_lineno)
            if frame.f_lineno == line:
                hits[0] += 1
                if hits[0] <= SHOW_HITS:
                    rows = []
                    first = hits[0] == 1            # attributes only for the first hit
                    if exprs:
                        for ex in exprs:
                            try:
                                obj = eval(ex, frame.f_globals, frame.f_locals)
                                rows.append("  %s = %s" % (ex, short(obj)))
                                if first:
                                    rows.extend(expand(obj, depth=2))
                            except Exception as e:
                                rows.append("  %s = <%s: %s>" % (ex, type(e).__name__, e))
                    else:
                        for name, val in list(frame.f_locals.items())[:25]:
                            rows.append("  %s = %s" % (name, short(val)))
                            if first:
                                rows.extend(expand(val, depth=1))
                    results.append("hit %d in %s()" % (hits[0], frame.f_code.co_name))
                    results.extend(rows)
        return local_trace

    def global_trace(frame, event, arg):
        if event == "call" and os.path.realpath(frame.f_code.co_filename) == target_path:
            return local_trace
        return None

    out_buf = io.StringIO()
    old_argv, old_cwd, failure = sys.argv, os.getcwd(), ""
    sys.argv = [script_path]
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    # Test clients (Starlette's TestClient, anyio portals, thread pools) run the code under test
    # in other threads, and sys.settrace covers only the current one.
    threading.settrace(global_trace)
    sys.settrace(global_trace)
    try:
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(out_buf):
            runpy.run_path(script_path, run_name="__main__")
    except SystemExit:
        pass
    except BaseException:
        failure = "".join(traceback.format_exc().splitlines(True)[-6:])
    finally:
        sys.settrace(None)
        threading.settrace(None)
        sys.argv = old_argv
        os.chdir(old_cwd)

    rel = os.path.relpath(target_path, ROOT).replace(os.sep, "/")
    out = []
    if hits[0]:
        out.append("PROBE %s:%d reached %d time(s)%s" % (
            rel, line, hits[0], "" if hits[0] <= SHOW_HITS else " (first %d shown)" % SHOW_HITS))
        out.extend(results)
    elif ran:
        out.append("PROBE %s:%d never ran. Lines of %s that ran inside functions: %s"
                   % (rel, line, rel, ranges(ran)))
    else:
        out.append("PROBE %s:%d never ran, and no function in %s ran at all - the script does not "
                   "reach that code." % (rel, line, rel))
    text = out_buf.getvalue().strip()
    if text:
        out.append("--- script output (last part) ---")
        out.append(text[-SCRIPT_TAIL:])
    if failure:
        out.append("--- the script raised ---")
        out.append(failure.rstrip())
    result = "\n".join(out)
    print(result if len(result) <= TOTAL else result[:TOTAL] + "\n[... cut]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
