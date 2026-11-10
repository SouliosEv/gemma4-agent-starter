"""Final check before submit_patch, in one call: python /tmp/rt/ready.py

Replaces the `git status --short && git diff` the agent runs before submitting (k23), and adds
what that call cannot show:
  1. every changed source file compiles, and every changed module imports;
  2. the related tests, compared with the original code: the test files the agent already
     checked with baseline.py, re-run after its last edit; if it never ran baseline.py, the test
     file that imports the changed module, recorded on the original code and compared;
  3. an estimate of the patch's chance from a naive Bayes model (ready_model.json) trained on
     162 earlier runs of this agent - see analysis/success_factors.ipynb, section 7;
  4. git status and the diff, with warnings for changed test files and stray untracked files.

Why (analysis/success_factors.ipynb, 193 runs of the 31B agent): runs that checked after their
last edit solved 65 % against 15 % without, and solved runs of the same task checked more often;
but baseline.py appeared in only 27 % of runs. The pre-submit `git status && git diff` call is in
almost every run, so the check rides on a call the agent makes anyway.

The model judges large patches as risky. That is an across-task effect (hard tasks need large
patches); within one task the solved run wrote the LARGER patch. So the advice never says
"make it smaller" - a low estimate only asks to re-check the issue's requirements.

Output order matters: the harness keeps the first 5000 characters, so the verdict comes first
and the diff last. Always exits 0: a non-zero exit reaches the model as an error without output.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import baseline as bl  # noqa: E402  (installed next to this file by install.py)

ROOT = bl.ROOT
TEST_TIMEOUT = 60          # per pytest run, as baseline.py
IMPORT_TIMEOUT = 30
DIFF_CHARS = 2600          # what is left of the 5000 the harness keeps
TEST_PATH = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)")
LOW, HIGH = 0.4, 0.6


def git(*args: str) -> str:
    return bl.git(*args).stdout


def changes() -> dict:
    """Changed tracked files with line counts, and untracked files."""
    tracked = []
    for line in git("diff", "--numstat", "HEAD").splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            add, rem, path = parts
            tracked.append((path, int(add) if add.isdigit() else 0, int(rem) if rem.isdigit() else 0))
    untracked = [p for p in git("ls-files", "--others", "--exclude-standard").splitlines() if p.strip()]
    return {"tracked": tracked, "untracked": untracked}


def is_source(path: str) -> bool:
    return path.endswith(".py") and not TEST_PATH.search(path) and not path.startswith(("build/", "tmp/"))


def is_new_source(path: str) -> bool:
    """An untracked .py counts as source only inside a package (or docs_src/); a repro.py in the
    repo root is a scratch file that would enter the patch."""
    return is_source(path) and (module_name(path) is not None or path.startswith("docs_src/"))


def is_cache(path: str) -> bool:
    return "__pycache__/" in path or path.endswith((".pyc", ".pyo"))


def module_name(path: str) -> str | None:
    """Dotted module for a file inside a package (a top-level dir with __init__.py), else None."""
    parts = path[:-3].split("/")
    if parts[0] == "src":
        parts = parts[1:]
    if not parts or not os.path.isfile(os.path.join(ROOT, *(["src"] if path.startswith("src/") else []),
                                                    parts[0], "__init__.py")):
        return None
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def compile_errors(paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        try:
            with open(os.path.join(ROOT, p), encoding="utf-8") as fh:
                compile(fh.read(), p, "exec")
        except SyntaxError as e:
            out.append("%s:%s  %s: %s" % (p, e.lineno, type(e).__name__, e.msg))
        except (OSError, ValueError) as e:
            out.append("%s  %s" % (p, e))
    return out


def import_errors(paths: list[str]) -> list[str]:
    bl.purge_pyc()   # import the source as it is now, not a stale .pyc of the same size
    out = []
    for mod in sorted({m for m in (module_name(p) for p in paths) if m}):
        try:
            r = subprocess.run([sys.executable, "-c", "import %s" % mod], cwd=ROOT, capture_output=True,
                               text=True, errors="replace", timeout=IMPORT_TIMEOUT)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode != 0:
            last = [ln for ln in r.stderr.strip().splitlines() if ln.strip()][-1:] or ["exit %d" % r.returncode]
            out.append("import %s  ->  %s" % (mod, last[0][:200]))
    return out


def pick_test_file(sources: list[str]) -> str | None:
    """The test file named after a changed module, else the first one that imports it."""
    tests = [f for f in git("ls-files", "*.py").splitlines() if bl.TEST_FILE.search(f)]
    for src in sources:
        stem = os.path.basename(src)[:-3]
        if stem == "__init__":
            stem = os.path.basename(os.path.dirname(src))
        named = [t for t in tests if os.path.basename(t) in ("test_%s.py" % stem, "%s_test.py" % stem)]
        if named:
            return sorted(named, key=len)[0]
    hits = bl.suggest_tests([], limit=1)
    return hits[0] if hits else None


def run_tests(sources: list[str]) -> dict:
    """{'ran': bool, 'targets': [...], 'new': {id: msg}, 'note': str}."""
    result = {"ran": False, "targets": [], "new": {}, "note": ""}
    targets = bl.recorded_targets()
    if not targets:
        tf = pick_test_file(sources)
        if not tf:
            result["note"] = "no test file imports the changed code - check the fix with a reproduction"
            return result
        key, state = bl.state_path([tf], None)
        res, tail, took, _aside, note = bl.run_on_original([tf], None, TEST_TIMEOUT)
        if note:
            result["note"] = note
        if res is None or bl.ran(res) == 0:
            result["note"] = "%s: no test ran on the original code (%s)" % (tf, (tail or "")[-120:].strip())
            return result
        with open(state, "w") as fh:
            json.dump(res, fh)
        bl.record_target(key, [tf], None)
        targets = [{"files": [tf], "k": None}]
    for t in targets[:3]:
        key, state = bl.state_path(t["files"], t.get("k"))
        try:
            with open(state) as fh:
                base = json.load(fh)
        except (OSError, ValueError):
            continue
        res, tail, took = bl.run_pytest(t["files"], t.get("k"), TEST_TIMEOUT)
        label = " ".join(t["files"]) + (" -k %r" % t["k"] if t.get("k") else "")
        if res is None:
            result["targets"].append("%s: %s" % (label, "TIMEOUT" if tail == "TIMEOUT" else "no report"))
            continue
        result["ran"] = True
        new = {k: v for k, v in bl.bad(res).items() if k not in bl.bad(base)}
        result["new"].update({k: v[1] for k, v in new.items()})
        result["targets"].append("%s: %s, %d new failure(s)" % (label, bl.counts(res), len(new)))
    return result


def estimate(features: dict) -> float | None:
    try:
        with open(os.path.join(HERE, "ready_model.json")) as fh:
            m = json.load(fh)
    except (OSError, ValueError):
        return None
    ll = {}
    for c in ("0", "1"):
        s = m["log_prior"][c]
        for j, name in enumerate(m["features"]):
            x, st = features[name], m["stats"][c][j]
            if m["binary"][j]:
                s += math.log(st if x > 0.5 else 1 - st)
            else:
                mean, var = st
                s += -0.5 * math.log(2 * math.pi * var) - (x - mean) ** 2 / (2 * var)
        ll[c] = s
    return 1 / (1 + math.exp(max(-50.0, min(50.0, ll["0"] - ll["1"]))))


def main() -> int:
    ch = changes()
    sources = [p for p, _, _ in ch["tracked"] if is_source(p)] + [p for p in ch["untracked"] if is_new_source(p)]
    changed_tests = [p for p, _, _ in ch["tracked"] if TEST_PATH.search(p)]
    stray = [p for p in ch["untracked"]
             if not is_new_source(p) and not p.startswith("build/") and not is_cache(p)]
    if not ch["tracked"] and not ch["untracked"]:
        print("READY CHECK: nothing changed in /workspace - there is no patch yet. Edit the source first.")
        return 0

    lines, problems = ["READY CHECK"], []
    comp = compile_errors(sources)
    imp = import_errors([p for p in sources if not any(p == c.split(":")[0] for c in comp)])
    lines.append("  compiles: " + ("FAIL\n    " + "\n    ".join(comp) if comp else "ok (%d file(s))" % len(sources)))
    lines.append("  imports:  " + ("FAIL\n    " + "\n    ".join(imp) if imp else "ok"))
    problems += comp + imp

    tests = {"ran": False, "targets": [], "new": {}, "note": ""}
    if not comp and not imp and sources:
        try:
            tests = run_tests(sources)
        except Exception as e:  # noqa: BLE001 - a broken check must not cost the submit
            tests["note"] = "test check skipped (%s)" % e
    for t in tests["targets"]:
        lines.append("  tests:    " + t)
    for cid, msg in list(tests["new"].items())[:6]:
        lines.append("    NEW FAILURE %s  %s" % (cid, msg[:150]))
    if tests["note"]:
        lines.append("  tests:    " + tests["note"])

    added = sum(a for p, a, _ in ch["tracked"] if is_source(p))
    removed = sum(r for p, _, r in ch["tracked"] if is_source(p))
    for p in ch["untracked"]:
        if is_new_source(p):
            try:
                with open(os.path.join(ROOT, p), encoding="utf-8", errors="replace") as fh:
                    added += sum(1 for _ in fh)
            except OSError:
                pass
    p = estimate({"files": len(sources), "added_log": math.log1p(added), "removed_log": math.log1p(removed),
                  "verdict_clean": 1.0 if tests["ran"] and not tests["new"] else 0.0,
                  "verdict_regress": 1.0 if tests["new"] else 0.0})
    if p is not None:
        lines.append("  estimate: %.0f %% (naive Bayes over 162 earlier runs of this agent, AUC 0.78)" % (100 * p))

    if comp or imp:
        verdict = "BROKEN - the hidden tests cannot even load this. Fix the error above, then run ready.py again."
    elif tests["new"]:
        verdict = "REGRESSIONS - tests that passed on the original code fail now. Fix them, then run ready.py again."
    elif p is not None and p < LOW:
        verdict = ("CHECKS PASS, LOW ESTIMATE - patches like this often miss a requirement. Compare the diff "
                   "below with every name, message, type and parallel implementation the issue states; "
                   "if all are covered, call submit_patch.")
    else:
        verdict = "READY - call submit_patch."
    if changed_tests:
        lines.append("  WARNING test files changed (stripped from the patch): %s - restore with git checkout --"
                     % ", ".join(changed_tests))
    if stray:
        lines.append("  WARNING untracked files outside build/ enter the patch: %s - remove scratch files"
                     % ", ".join(stray[:6]))
    lines.append("VERDICT: " + verdict)

    lines.append("\n== git status --short")
    lines.append(git("status", "--short").rstrip() or "(clean)")
    diff = git("diff", "HEAD")
    lines.append("== git diff (%d chars)" % len(diff))
    lines.append(diff if len(diff) <= DIFF_CHARS else diff[:DIFF_CHARS] + "\n... (diff cut; `git diff` shows the rest)")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print("ready.py failed (%s: %s). Fall back to: git status --short && git diff" % (type(exc).__name__, exc))
        sys.exit(0)
