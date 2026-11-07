"""Notebook cell source for a scorer-like task sandbox, shared by the gold check and the eval.

Method from zbigniewkirchner/gemma-4-agent-do-gold-patches-pass-locally (127/129 gold patches
pass there, 52/129 under the plain subprocess sandbox). The published harness runs every task in
a clean python:3.13-slim image with pytest 8.4.2, the newest competition wheel of every package,
the imp/telnetlib shims and the repo on the path. A notebook's subprocess sandbox has none of
that: its venv sees every Kaggle package, `install_test_dependencies` returns at once, and
test-only packages are missing from wheels/. This cell gives each sandbox a clean venv on
Python 3.13 that points at a per-repo "scorer image" folder, and replaces the no-op hook.

Differences from the original: our notebooks run the organisers' Python 3.12 image (the vLLM
wheels are cp312), so the scorer's Python 3.13 comes from the standalone build in the
local-eval-pythons dataset and every sandbox venv is rebuilt on it.

The calibration table makes PUBLIC tasks gradable (their tests expect the package versions of
their own time). The hidden tasks were filtered so their gold patches pass on the scorer, so
nothing here is something the agent could know or should rely on.
"""

DATASETS = [
    "zbigniewkirchner/gemma-4-agent-local-eval-pythons",
    "zbigniewkirchner/gemma-4-agent-local-eval-wheels",
]

CELL = r'''
# Scorer-like task sandbox (see scripts/scorer_sandbox.py for the why).
import glob
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version
from swegemma.sandbox.subprocess import SubprocessManager
import swegemma.harness.agent_runner as _agent_runner
import swegemma.harness.container_setup as _container_setup
import swegemma.harness.verification as _verification

SCORER_COMP = Path(glob.glob('/kaggle/input/**/tasks.jsonl', recursive=True)[0]).parent
SCORER_EXTRA = Path(glob.glob('/kaggle/input/**/inline_snapshot-*.whl', recursive=True)[0]).parent
SCORER_PYDS = Path(glob.glob('/kaggle/input/**/cpython-3.13-linux.tgz.bin', recursive=True)[0]).parent
assert (SCORER_COMP / 'docker' / 'imp.py').exists(), 'competition docker/ shims missing'
# Not under /kaggle/working: that folder becomes the notebook's output, and a whole Python install
# there (thousands of files) made every `kaggle kernels output` download hit the API rate limit.
SCORER_WORK = Path('/tmp/scorer')
SCORER_WORK.mkdir(parents=True, exist_ok=True)
NB_TAG = f'cp{sys.version_info.major}{sys.version_info.minor}'
SCORER_TASK = {'id': None}   # set to the task id before each evaluate_task call


def fits(w, tag):
    py, abi, plat = w.name[:-4].split('-')[-3:]
    if plat != 'any' and 'linux' not in plat:
        return False
    if abi == 'abi3':   # cp311-abi3 works on 3.11 and newer
        return int(py.split('.')[0][2:]) <= int(tag[2:])
    return any(t.startswith('py3') for t in py.split('.')) or tag in py.split('.')


norm = lambda n: re.sub(r'[-_.]+', '_', n).lower()
SCORER_WHEELS = {}   # package -> [(version, wheel)]
for _w in [*(SCORER_COMP / 'wheels').glob('*.whl'), *SCORER_EXTRA.glob('*.whl'), *SCORER_PYDS.glob('*.whl')]:
    _name, _ver = _w.name.split('-')[:2]
    try:
        SCORER_WHEELS.setdefault(norm(_name), []).append((Version(_ver), _w))
    except Exception:
        pass

OWN = {'fastapi/fastapi': 'fastapi', 'Textualize/rich': 'rich', 'psf/requests': 'requests',
       'encode/httpx': 'httpx'}
# brotlicffi makes httpx add 'br' to Accept-Encoding, which breaks fastapi header tests.
ONLY_FOR = {'pytest_httpbin': {'psf/requests'}, 'httpbin': {'psf/requests'},
            'flasgger': {'psf/requests'}, 'brotlicffi': {'psf/requests', 'encode/httpx'},
            'brotli': {'encode/httpx'}, 'zstandard': {'encode/httpx'}}
_PY = {NB_TAG: Path(sys.executable)}


def python_for(tag):
    """The notebook's own interpreter, or a standalone CPython build from the dataset."""
    if tag not in _PY:
        ver = f'{tag[2]}.{tag[3:]}'
        dest = SCORER_WORK / f'py{tag}'
        exe = dest / 'python' / 'bin' / f'python{ver}'
        if not exe.exists():
            with tarfile.open(SCORER_PYDS / f'cpython-{ver}-linux.tgz.bin', 'r:gz') as t:
                t.extractall(dest)
        _PY[tag] = exe
    return _PY[tag]


_BASE = {}


def base_for(repo, tag):
    """One 'scorer image' site folder per repo and Python: what Dockerfile.sandbox installs."""
    if (repo, tag) not in _BASE:
        sel = {}
        for name, opts in SCORER_WHEELS.items():
            opts = [(v, w) for v, w in opts if fits(w, tag)]
            if not opts or name == OWN[repo] or (name in ONLY_FOR and repo not in ONLY_FOR[name]):
                continue
            comp = [(v, w) for v, w in opts if w.parent == SCORER_COMP / 'wheels']
            if name in ('pytest', 'pytest_timeout'):
                sel[name] = next(w for v, w in opts if str(v) in ('8.4.2', '2.1.0'))
            elif comp:
                sel[name] = max(comp)[1]   # the harness injects the newest competition wheel
            elif name != 'pygments':      # old Pygments wheels are only for per-task pins
                sel[name] = max(opts)[1]
        d = SCORER_WORK / f'site_{OWN[repo]}_{tag}'
        shutil.rmtree(d, ignore_errors=True)
        subprocess.run([str(python_for(tag)), '-m', 'pip', 'install', '-q', '--no-index', '--no-deps',
                        '--ignore-requires-python', '--target', str(d), *map(str, sel.values())],
                       check=True)
        for shim in ('imp.py', 'telnetlib.py'):
            shutil.copy(SCORER_COMP / 'docker' / shim, d / shim)
        _BASE[(repo, tag)] = (d, sel)
    return _BASE[(repo, tag)]


# Public-task calibration, each entry found from the pytest output of a failing gold patch.
CALIBRATION = {
    # old rich tests compare coloured output 1:1, so they need the Pygments of their time
    'rich_3064': {'pygments': '2.15.1'}, 'rich_3130': {'pygments': '2.15.1'},
    'rich_3296': {'pygments': '2.16.1'}, 'rich_3469': {'pygments': '2.18.0'},
    'rich_3782': {'pygments': '2.19.2'}, 'rich_4070': {'pygments': '2.19.2'},
    'rich_4079': {'pygments': '2.20.0'},
    # the httpbin test server (werkzeug 3.1) crashes on a redirect to port -1, 2.3 does not
    'requests_6589': {'werkzeug': '2.3.8', 'flask': '2.3.3'},
    'requests_6592': {'werkzeug': '2.3.8', 'flask': '2.3.3'},
    'requests_6629': {'werkzeug': '2.3.8', 'flask': '2.3.3'},
}
TASK_PYTHON = {'requests_6757': 'cp312',   # 3.13 turned on VERIFY_X509_STRICT
               'rich_3472': 'cp312'}       # 3.13 changed the AttributeError message tested
ASYNC_SHIM = {'fastapi_15745', 'fastapi_15763', 'fastapi_15785'}   # async tests, -p no:anyio
NO_CERT_TIME = {'requests_6757'}   # the test certificates have expired since

SHIM = SCORER_WORK / 'shims'
(SHIM / 'swe_async_shim-0.1.dist-info').mkdir(parents=True, exist_ok=True)
(SHIM / 'swe_async_shim-0.1.dist-info' / 'METADATA').write_text(
    'Metadata-Version: 2.1\nName: swe-async-shim\nVersion: 0.1\n')
(SHIM / 'swe_async_shim-0.1.dist-info' / 'entry_points.txt').write_text(
    '[pytest11]\nswe_async_shim = swe_async_shim\n')
(SHIM / 'swe_async_shim.py').write_text(
    'import asyncio, inspect\n'
    'import pytest\n\n\n'
    '@pytest.hookimpl(tryfirst=True)\n'
    'def pytest_pyfunc_call(pyfuncitem):\n'
    '    if inspect.iscoroutinefunction(pyfuncitem.obj):\n'
    '        args = {a: pyfuncitem.funcargs[a] for a in pyfuncitem._fixtureinfo.argnames}\n'
    '        asyncio.run(pyfuncitem.obj(**args))\n'
    '        return True\n')
(SHIM / 'swe_no_cert_time.py').write_text(
    'import ssl\n\n'
    '_new = ssl.SSLContext.__new__\n\n\n'
    'def _new_no_time(cls, *args, **kwargs):\n'
    '    ctx = _new(cls, *args, **kwargs)\n'
    '    ctx.verify_flags |= 0x200000   # X509_V_FLAG_NO_CHECK_TIME\n'
    '    return ctx\n\n\n'
    'ssl.SSLContext.__new__ = staticmethod(_new_no_time)\n')


def poetry_to_pep440(spec):
    spec = spec if isinstance(spec, str) else spec.get('version', '')
    m = re.fullmatch(r'\^(\d+)(\.\d+)?(\.\d+)?', spec.strip())
    return f'>={spec.strip()[1:]},<{int(m.group(1)) + 1}' if m else ('' if spec.strip() == '*' else spec)


SCORER_PICKS = {}


def scorer_setup_env(docker, sandbox_id, repo='', **kwargs):
    """Replacement for install_test_dependencies, which is a no-op for subprocess sandboxes."""
    tid = SCORER_TASK['id']
    tag = TASK_PYTHON.get(tid, 'cp313')
    site = Path(docker.exec(sandbox_id,
                            'python -c "import site; print(site.getsitepackages()[0])"').stdout.strip())
    if tag != NB_TAG:   # rebuild the sandbox venv on the scorer's interpreter
        venv_dir = site.parents[2]
        subprocess.run([str(python_for(tag)), '-m', 'venv', '--clear', '--without-pip',
                        str(venv_dir)], check=True)
        site = next(venv_dir.glob('lib/python3*/site-packages'))
    ws = docker.exec(sandbox_id, 'pwd').stdout.strip()
    base, sel = base_for(repo, tag)
    # like the harness: src/ layouts importable, the image packages, then /workspace subfolders
    (site / '00_src.pth').write_text(f'{ws}/src\n')
    (site / '01_scorer_base.pth').write_text(f'{base}\n')
    (site / 'zz_workspace_paths.pth').write_text(
        '\n'.join(str(p) for p in Path(ws).iterdir() if p.is_dir() and not p.name.startswith('.')) + '\n')
    if tid in ASYNC_SHIM:
        (site / '02_async_shim.pth').write_text(f'{SHIM}\n')
    if tid in NO_CERT_TIME:   # a .pth line starting with 'import' runs at interpreter startup
        (site / '03_no_cert_time.pth').write_text(
            f'import sys; sys.path.insert(0, {str(SHIM)!r}); import swe_no_cert_time\n')

    # the newest versions the snapshot's pyproject.toml allows, and what those wheels require
    try:
        data = tomllib.loads(Path(ws, 'pyproject.toml').read_text())
    except Exception:
        data = {}
    reqs = list(data.get('project', {}).get('dependencies', []))
    reqs += [n + poetry_to_pep440(s) for n, s in
             data.get('tool', {}).get('poetry', {}).get('dependencies', {}).items() if n != 'python']
    picks, queue, seen = {}, list(reqs), set()
    while queue:
        try:
            req = Requirement(queue.pop(0))
        except Exception:
            continue
        key = norm(req.name)
        if key in seen or key == OWN.get(repo) or (req.marker and not req.marker.evaluate({'extra': ''})):
            continue
        seen.add(key)
        options = [(v, w) for v, w in SCORER_WHEELS.get(key, [])
                   if fits(w, tag) and req.specifier.contains(v, prereleases=True)
                   and not (key in ONLY_FOR and repo not in ONLY_FOR[key])]
        if options:
            best = max(options)[1]
            if best != sel.get(key):
                picks[key] = best
            with zipfile.ZipFile(best) as z:
                meta = next(n for n in z.namelist() if n.endswith('.dist-info/METADATA'))
                queue += [l.split(':', 1)[1].strip() for l in z.read(meta).decode().splitlines()
                          if l.startswith('Requires-Dist:')]
    for name, ver in CALIBRATION.get(tid, {}).items():
        picks[name] = next(w for v, w in SCORER_WHEELS[name] if str(v) == ver and fits(w, tag))
    if picks:
        subprocess.run([str(python_for(tag)), '-m', 'pip', 'install', '-q', '--no-index', '--no-deps',
                        '--upgrade', '--ignore-requires-python', '--target', str(site),
                        *map(str, picks.values())], check=True)
    SCORER_PICKS[tid] = [tag] + sorted(p.name.split('-')[0] + '==' + p.name.split('-')[1]
                                       for p in picks.values())


for _mod in (_verification, _agent_runner, _container_setup):
    _mod.install_test_dependencies = scorer_setup_env


def use_scorer_sandbox(evaluator, timeout_seconds):
    """Swap the evaluator's sandbox for one whose venv sees no Kaggle packages."""
    evaluator.sandbox = evaluator.docker = SubprocessManager(
        timeout_seconds=timeout_seconds, system_site_packages=False)
    return evaluator


print(f'scorer-like sandbox ready: notebook {NB_TAG}, task Python cp313 from {SCORER_PYDS}, '
      f'{sum(len(v) for v in SCORER_WHEELS.values())} wheels')
'''
