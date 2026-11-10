"""End-to-end test of ready.py (k23) in a throwaway git repo, run with the WSL lab venv.

Scenarios: nothing changed / correct edit (no baseline yet) / regression / syntax error /
import error / reuse of a baseline.py target / warnings for a changed test file and a stray file.
Usage (WSL lab venv, needs pytest):
  ~/gemma-lab/.venv/bin/python scripts/check_ready_e2e.py submission/skills/repo-tools/scripts
"""
import os
import shutil
import subprocess
import sys
import tempfile

SCRIPTS = sys.argv[1]
ORIG_MOD = '''def add(a, b):
    return a + b


def greet(name):
    return "hello " + name
'''
TESTS = '''from pkg.mod import add, greet


def test_add():
    assert add(2, 3) == 5


def test_greet():
    assert greet("x") == "hello x"
'''
FAILED = []


def sh(root, *cmd):
    return subprocess.run(list(cmd), cwd=root, capture_output=True, text=True)


def fresh():
    root = tempfile.mkdtemp(prefix="ready_e2e_")
    tmp = tempfile.mkdtemp(prefix="ready_tmp_")
    os.makedirs(os.path.join(root, "pkg"))
    os.makedirs(os.path.join(root, "tests"))
    open(os.path.join(root, "pkg", "__init__.py"), "w").close()
    open(os.path.join(root, "pkg", "mod.py"), "w").write(ORIG_MOD)
    open(os.path.join(root, "tests", "test_mod.py"), "w").write(TESTS)
    for c in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        sh(root, "git", *c)
    return root, tmp


def run(root, tmp, script, *args):
    env = dict(os.environ, SKILL_ROOT=root, TMPDIR=tmp, PYTHONPATH=root)
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, script), *args], cwd=root, env=env,
                       capture_output=True, text=True)
    return r.stdout + r.stderr


def check(name, out, *wanted, absent=()):
    ok = all(w in out for w in wanted) and not any(a in out for a in absent)
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        FAILED.append(name)
        print("   wanted %s, absent %s\n   ---\n   %s" % (wanted, absent, out[:1500].replace("\n", "\n   ")))
    return out


def edit(root, text, path="pkg/mod.py"):
    open(os.path.join(root, path), "w").write(text)


# 1 nothing changed
root, tmp = fresh()
check("1 nothing changed", run(root, tmp, "ready.py"), "nothing changed")

# 2 correct edit, no baseline yet -> picks tests/test_mod.py, records on the original, compares
root, tmp = fresh()
edit(root, ORIG_MOD + '\n\ndef shout(name):\n    return greet(name).upper()\n')
out = check("2 correct edit", run(root, tmp, "ready.py"),
            "compiles: ok", "imports:  ok", "tests/test_mod.py: 2 passed", "0 new failure", "estimate:",
            "VERDICT: ", "== git diff", "+def shout", absent=("BROKEN", "REGRESSIONS"))
print("   " + [ln for ln in out.splitlines() if ln.startswith("VERDICT")][0])
print("   " + [ln for ln in out.splitlines() if "estimate" in ln][0].strip())

# 3 regression
root, tmp = fresh()
edit(root, ORIG_MOD.replace("return a + b", "return a - b"))
check("3 regression", run(root, tmp, "ready.py"), "NEW FAILURE", "test_add", "VERDICT: REGRESSIONS")

# 4 syntax error
root, tmp = fresh()
edit(root, ORIG_MOD.replace("return a + b", "return a + b }"))
check("4 syntax error", run(root, tmp, "ready.py"), "compiles: FAIL", "pkg/mod.py:2", "VERDICT: BROKEN")

# 5 import error (the E4B fastapi_14430 kind)
root, tmp = fresh()
edit(root, "from os import does_not_exist\n" + ORIG_MOD)
check("5 import error", run(root, tmp, "ready.py"), "imports:  FAIL", "import pkg.mod", "ImportError",
      "VERDICT: BROKEN")

# 6 agent ran baseline.py first on its own choice; ready.py re-runs that target after a later edit
root, tmp = fresh()
edit(root, ORIG_MOD + "\n\nX = 1\n")
b = run(root, tmp, "baseline.py", "tests/test_mod.py", "-k", "test_greet")
check("6a baseline.py records -k target", b, "BASELINE recorded")
edit(root, ORIG_MOD.replace('"hello "', '"hi "'))
check("6b ready.py reuses that target", run(root, tmp, "ready.py"),
      "tests/test_mod.py -k 'test_greet'", "NEW FAILURE", "VERDICT: REGRESSIONS")

# 7 changed test file + stray untracked file; the agent's source edit is fine
root, tmp = fresh()
edit(root, ORIG_MOD + "\n\nY = 2\n")
edit(root, TESTS + "\n\ndef test_extra():\n    assert True\n", path="tests/test_mod.py")
open(os.path.join(root, "repro.py"), "w").write("print(1)\n")
check("7 warnings", run(root, tmp, "ready.py"), "WARNING test files changed", "tests/test_mod.py",
      "WARNING untracked files outside build/", "repro.py")

# 8 install.py copies ready.py, baseline.py and the model next to each other
inst_tmp = tempfile.mkdtemp(prefix="ready_inst_")
work = tempfile.mkdtemp(prefix="ready_wrap_")
shutil.copytree(SCRIPTS, os.path.join(work, "scripts"))
r = subprocess.run([sys.executable, "scripts/install.py"], cwd=work, env=dict(os.environ, TMPDIR=inst_tmp),
                   capture_output=True, text=True)
inst = r.stdout + r.stderr
have = sorted(os.listdir(os.path.join(inst_tmp, "rt")))
check("8 install.py", inst + " " + " ".join(have), "ready.py", "ready_model.json", "/tmp/rt/ready.py",
      absent=("Missing",))

print("\nALL PASS" if not FAILED else "\nFAILED: %s" % FAILED)
