"""Run test files the way the grader does, and report only what changed since the first run.

Usage (k21): installed to /tmp/rt by install.py, then run with run_command:
    python /tmp/rt/baseline.py tests/test_x.py [-k test_name]
Also accepted, as run_skill_script args (an object):
    {"file": "tests/test_x.py"}  or  {"file": "tests/test_x.py", "k": "test_name"}
The older list form also works:
    baseline.py TEST_FILE [TEST_FILE ...] [-k EXPR] [--timeout SECONDS] [--reset]

The first call records which tests fail on the original code - if you have already edited,
your edits are set aside with git stash for that run, restored, and compared at once. Every
later call with the same arguments reports the failures that are NEW - those are yours - and
the ones that are gone. The grader runs the whole file and needs every test in it to pass, so
this runs the whole file too unless you narrow it with -k. Each pytest run stops after 60 s
(--timeout); a file that slow is reported with the advice to narrow it with -k.

Runs inside the task sandbox from a temporary directory, so every path is resolved
against /workspace (see _find_root; SKILL_ROOT overrides it for testing).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

def _find_root():
    """/workspace in the scorer's container. The local subprocess sandbox has no /workspace and
    rewrites the path only in command strings, but starts every command in the real workspace,
    and bash exports that directory as PWD before the wrapper moves to a temp dir."""
    for cand in (os.environ.get("SKILL_ROOT"), "/workspace", os.environ.get("PWD")):
        if cand and os.path.isdir(os.path.join(cand, ".git")):
            return cand
    return os.environ.get("SKILL_ROOT") or "/workspace"


ROOT = _find_root()
SHOW = 8
# The sandbox's own tmp (TMPDIR), not a /tmp that the local subprocess sandbox shares between
# tasks: the state below is keyed by test file name, and tests/test_utils.py recurs across tasks.
TMP = (os.environ.get("TMPDIR") or "/tmp") if os.name != "nt" else os.environ.get("TEMP", ".")


def purge_pyc(paths: list[str] | None = None) -> None:
    """Delete the cached bytecode of every changed .py file before a test run.

    Python reuses a .pyc when the source's mtime (whole seconds) and size match. The stash /
    restore around the original-code run can put back a file of the same size within the same
    second, and then the "original" run imports the EDITED bytecode (or the reverse): found in
    the k23 ready.py test, where a + -> - fix showed its regression on both sides and was
    reported as "0 new failures". A one-character fix is exactly that case.
    `paths`: the edited files, for the run while they are stashed (git then shows no diff)."""
    changed = list(paths or [])
    changed += git("diff", "--name-only", "HEAD").stdout.splitlines()
    changed += git("ls-files", "--others", "--exclude-standard").stdout.splitlines()
    for rel in set(changed):
        if not rel.endswith(".py"):
            continue
        d, stem = os.path.split(os.path.join(ROOT, rel))
        cache = os.path.join(d, "__pycache__")
        try:
            for name in os.listdir(cache):
                if name.startswith(stem[:-3] + ".") and name.endswith(".pyc"):
                    os.remove(os.path.join(cache, name))
        except OSError:
            pass


def run_pytest(files: list[str], k: str | None, timeout: int) -> tuple[dict | None, str, float]:
    purge_pyc()
    xml_path = os.path.join(TMP, "_baseline_%d.xml" % os.getpid())
    # Same command and flags as the grader (swegemma/harness/verification.py).
    cmd = [sys.executable, "-s", "-m", "pytest", *files, "--junitxml", xml_path,
           "-p", "no:anyio", "-o", "timeout=0", "-o", "python_classes=Test* *Test", "-q"]
    if k:
        cmd += ["-k", k]
    env = dict(os.environ, PYTHONSAFEPATH="1", PYTHONNOUSERSITE="1")
    if os.path.exists(xml_path):
        os.remove(xml_path)
    t0 = time.time()
    try:
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                           errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "TIMEOUT", time.time() - t0
    took = time.time() - t0
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-8:])
    if not os.path.exists(xml_path):
        return None, tail, took
    results: dict[str, list[str]] = {}
    try:
        for tc in ET.parse(xml_path).iter("testcase"):
            cid = "%s::%s" % (tc.get("classname", ""), tc.get("name", ""))
            status, msg = "passed", ""
            for child in tc:
                if child.tag in ("failure", "error"):
                    status = child.tag
                    raw = (child.get("message") or "").strip()
                    msg = raw.splitlines()[0][:150] if raw else ""
                    if msg in ("", "collection failure"):
                        # The useful part is the "E   SomeError: ..." lines of the traceback.
                        elines = [ln.strip() for ln in (child.text or "").splitlines()
                                  if ln.lstrip().startswith("E ")
                                  and any(c.isalpha() for c in ln.lstrip()[1:])]
                        if elines:
                            detail = " | ".join(e[1:].strip() for e in elines[-2:])[:200]
                            msg = ("collection failure: " + detail) if msg else detail
                elif child.tag == "skipped" and status == "passed":
                    status = "skipped"
            results[cid] = [status, msg]
    except ET.ParseError:
        return None, tail, took
    finally:
        try:
            os.remove(xml_path)
        except OSError:
            pass
    return results, tail, took


def git(*args: str) -> subprocess.CompletedProcess:
    # The sandbox repo may have no identity configured, and stash creates commits.
    return subprocess.run(["git", "-c", "user.name=baseline", "-c", "user.email=baseline@local",
                           *args], cwd=ROOT, capture_output=True, text=True, errors="replace")


def run_on_original(files: list[str], k: str | None, timeout: int):
    """Run the tests with the agent's edits to tracked files set aside, then restore them.

    The model often edits before it asks for a baseline. Recording that run would label
    failures its own edit caused as 'already failing - not yours'."""
    edited = [f for f in git("diff", "--name-only", "HEAD").stdout.splitlines() if f.strip()]
    if not edited:
        return run_pytest(files, k, timeout) + ([], "")
    if git("stash", "push", "-q").returncode != 0:
        return run_pytest(files, k, timeout) + ([], "could not set your edits aside, so this "
                                                "baseline includes them")
    try:
        purge_pyc(edited)          # the stash hides the edit from git, so name the files
        result = run_pytest(files, k, timeout)
    finally:
        restored = git("stash", "pop", "-q").returncode == 0
        if not restored:
            git("checkout", "--", ".")
            restored = git("stash", "pop", "-q").returncode == 0
        purge_pyc(edited)          # and drop the original's bytecode before the edit runs
    note = "" if restored else "RESTORE FAILED - run `git stash pop` now, your edits are in the stash"
    return result + (edited, note)


def counts(res: dict) -> str:
    c = {"passed": 0, "failure": 0, "error": 0, "skipped": 0}
    for status, _ in res.values():
        c[status] = c.get(status, 0) + 1
    return "%d passed, %d failed, %d errors, %d skipped" % (c["passed"], c["failure"], c["error"], c["skipped"])


def bad(res: dict) -> dict:
    return {k: v for k, v in res.items() if v[0] in ("failure", "error")}


def is_collection(cid: str, msg: str) -> bool:
    # pytest reports a module that fails to import as a testcase with an empty classname.
    return cid.startswith("::") or msg.startswith("collection failure")


def ran(res: dict) -> int:
    """Tests that actually executed, i.e. not collection errors."""
    return sum(1 for cid, (_, msg) in res.items() if not is_collection(cid, msg))


def report_failure(tail: str, target: str, timeout: int) -> None:
    if tail == "TIMEOUT":
        print("TIMEOUT after %ds on %s: too slow to run whole. Rerun with -k and the name of "
              "the tests nearest your change: python /tmp/rt/baseline.py FILE -k NAME" % (timeout, target))
    else:
        print("pytest produced no report for %s (collection or import error?):\n%s" % (target, tail))


def compare(base: dict, res: dict, took: float, target: str) -> None:
    now_bad, base_bad = bad(res), bad(base)
    new = {k: v for k, v in now_bad.items() if k not in base_bad}
    still = [k for k in now_bad if k in base_bad]
    fixed = [k for k in base_bad if k not in now_bad and k in res]

    print("vs baseline, %s: %s (%.1fs)" % (target, counts(res), took))
    if new:
        print("NEW FAILURES - yours (%d):" % len(new))
        for cid, (status, msg) in list(new.items())[:SHOW]:
            print("  %s [%s]  %s" % (cid, status, msg))
        if any(is_collection(cid, msg) for cid, (_, msg) in new.items()):
            print("The file no longer imports - your edit broke it.")
    if fixed:
        print("FIXED since baseline (%d): %s" % (len(fixed), ", ".join(fixed[:SHOW])))
    if still:
        print("Still failing since baseline - not yours (%d)" % len(still))
    if new:
        print("VERDICT: regressions. The grader needs every test in this file to pass.")
    elif still:
        print("VERDICT: no regressions. %d test(s) failed before your edit and still fail." % len(still))
    else:
        print("VERDICT: no regressions, every test in %s passes." % target)


TEST_FILE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test)\.py$")


def suggest_tests(missing: list[str], limit: int = 5) -> list[str]:
    """Real test files for a guessed path: the ones importing what the agent changed, then the
    closest names. Lab 2026-11-09 (fastapi_14297): the model invented two test paths and spent
    six calls searching for the real ones after the fix was already done."""
    import difflib
    tests = [f for f in git("ls-files", "*.py").stdout.splitlines() if TEST_FILE.search(f)]
    if not tests:
        return []
    picked: list[str] = []
    changed = [f for f in git("diff", "--name-only", "HEAD").stdout.splitlines()
               if f.endswith(".py") and not TEST_FILE.search(f)]
    for f in changed:
        mod = f[:-3]
        if mod.endswith("/__init__"):
            mod = mod[: -len("/__init__")]
        if mod.startswith("src/"):
            mod = mod[4:]
        dotted = mod.replace("/", ".")
        for t in git("grep", "-l", "-F", "-e", dotted, "--", *tests).stdout.splitlines():
            if t not in picked:
                picked.append(t)
    for m in missing:
        for t in difflib.get_close_matches(m, tests, n=3, cutoff=0.5):
            if t not in picked:
                picked.append(t)
    return picked[:limit]


def object_argv(argv: list[str]) -> list[str]:
    """Arguments passed as an object arrive as '--key value' pairs (ADK's run_skill_script:
    args={"file": "tests/test_x.py", "k": "name"} -> --file tests/test_x.py --k name).
    The object form is what the prompt asks for: vLLM 0.19.1's Gemma 4 parser can loop forever
    on an ARRAY element that contains ']' and lacks the <|"|> string delimiters, freezing the
    whole server (pytest ids like test_x[param] contain brackets). k/keyword/test -> -k,
    timeout -> --timeout, reset -> --reset; any other key holds test files. The list form
    passes through."""
    out, i = [], 0
    while i < len(argv):
        m = re.match(r"^--([A-Za-z_][\w-]*)$", argv[i])
        if m and m.group(1).lower() == "reset":
            out.append("--reset")
            i += 1
            if i < len(argv) and argv[i].lower() in ("true", "1", "yes"):
                i += 1
            continue
        if m and i + 1 < len(argv):
            key, val = m.group(1).lower(), argv[i + 1]
            i += 2
            if key in ("k", "keyword", "test", "test_name", "name", "select"):
                out += ["-k", val]
            elif key == "timeout":
                out += ["--timeout", val]
            else:
                out += [w.strip("\"'`[]") for w in re.split(r"[\s,;]+", val) if w.strip("\"'`[]")]
            continue
        out.append(argv[i])
        i += 1
    return out


INDEX = os.path.join(TMP, "_baseline_index.json")


def state_path(files: list[str], k: str | None) -> tuple[str, str]:
    key = hashlib.sha1(json.dumps([ROOT, sorted(files), k]).encode()).hexdigest()[:12]
    return key, os.path.join(TMP, "_baseline_state_%s.json" % key)


def record_target(key: str, files: list[str], k: str | None) -> None:
    """Remember which test files have a recorded baseline, so ready.py (k23) can re-run exactly
    the checks the agent chose, after its last edit."""
    try:
        with open(INDEX) as fh:
            index = json.load(fh)
    except (OSError, ValueError):
        index = {}
    index[key] = {"root": ROOT, "files": list(files), "k": k}
    try:
        with open(INDEX, "w") as fh:
            json.dump(index, fh)
    except OSError:
        pass


def recorded_targets() -> list[dict]:
    try:
        with open(INDEX) as fh:
            index = json.load(fh)
    except (OSError, ValueError):
        return []
    return [v for v in index.values() if v.get("root") == ROOT]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*")
    ap.add_argument("-k", default=None)
    # 60 s per pytest run: fastapi and rich test files take 1-3 s, requests files up to about
    # 100 s, and this script runs the file twice in one call (original code, then the edit).
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--reset", action="store_true")
    try:
        a = ap.parse_args(object_argv(sys.argv[1:]))
    except SystemExit:
        # A non-zero exit becomes a tool error with no output, so say what went wrong instead.
        print('baseline: bad arguments. Use: python /tmp/rt/baseline.py tests/test_x.py')
        return 0
    if not a.files:
        print('baseline: name a test file, e.g. python /tmp/rt/baseline.py tests/test_x.py')
        return 0

    missing = [f for f in a.files if not os.path.exists(os.path.join(ROOT, f))]
    if missing:
        print("baseline: no such file under %s: %s" % (ROOT, ", ".join(missing)))
        hints = suggest_tests(missing)
        if hints:
            print("Test files that exist and fit: %s" % ", ".join(hints))
        return 0

    key, state = state_path(a.files, a.k)
    target = " ".join(a.files) + (" -k %r" % a.k if a.k else "")

    if not (a.reset or not os.path.exists(state)):
        res, tail, took = run_pytest(a.files, a.k, a.timeout)
        if res is None:
            report_failure(tail, target, a.timeout)
            return 0
        with open(state) as fh:
            compare(json.load(fh), res, took, target)
        return 0

    res, tail, took, set_aside, note = run_on_original(a.files, a.k, a.timeout)
    if note:
        print(note)
    if res is None:
        report_failure(tail, target, a.timeout)
        return 0
    if ran(res) == 0:
        # Recording this would make every later run say "no regressions" while
        # checking nothing, so refuse and show why.
        why = [msg for _, msg in res.values() if msg] or [tail]
        print("NO TEST RAN in %s - nothing recorded. A baseline of zero tests cannot detect "
              "regressions.\n  %s" % (target, "\n  ".join(why[:3])))
        print("Fix an import error in the source if it is yours; otherwise pick another test file.")
        return 0
    with open(state, "w") as fh:
        json.dump(res, fh)
    record_target(key, a.files, a.k)
    print("BASELINE recorded for %s: %s (%.1fs)" % (target, counts(res), took))
    if set_aside:
        print("Recorded on the original code: your edits to %s were set aside for that run "
              "and restored." % ", ".join(set_aside[:4]))
    pre = bad(res)
    if pre:
        print("Already failing before your edit - not yours, ignore (%d):" % len(pre))
        for cid, (_, msg) in list(pre.items())[:SHOW]:
            print("  %s  %s" % (cid, msg))
    if set_aside:
        # Asked for after editing, so compare the edits in this same call.
        res, tail, took = run_pytest(a.files, a.k, a.timeout)
        if res is None:
            report_failure(tail, target, a.timeout)
        else:
            compare(json.load(open(state)), res, took, target)
    print("Rerun only after you change the edit again; a passing result will pass again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
