"""Generate a packaging notebook for the current submission/, in the layout of
flexonafft/gemma-4-budget-aware-coding-agent-v2: every submission file inline, a cell of
configuration checks, and a reproducible submission.zip. It runs no model and submits nothing.

Usage:
    python scripts/build_package_notebook.py [--name k16]

Writes kaggle/package/<name>-package.ipynb. The expected budgets, tools and file list in
the checks cell are read from submission/ when the notebook is generated, so a notebook
that passes its checks on Kaggle holds exactly what was in the repo at that moment.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SUBMISSION = ROOT / "submission"
OUT_DIR = ROOT / "kaggle" / "package"
ALLOWED_SUFFIXES = {".yaml", ".yml", ".md", ".txt", ".py", ".json", ".safetensors"}


def literal(text: str) -> str:
    """A Python literal for text that stays readable when it can."""
    for quote in ("'''", '"""'):
        if quote not in text and not text.endswith("\\") and not text.endswith(quote[0]):
            return f"r{quote}{text}{quote}"
    return json.dumps(text, ensure_ascii=False)


def code(src: str) -> dict:
    return {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [],
            "source": src.splitlines(keepends=True)}


class _Include(yaml.SafeLoader):
    pass


_Include.add_constructor("!include", lambda loader, node: loader.construct_scalar(node))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--name", default="k16", help="submission name used in the notebook title and file name")
    args = ap.parse_args()

    files = {p.relative_to(SUBMISSION).as_posix(): p.read_text(encoding="utf-8")
             for p in sorted(SUBMISSION.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}
    bad = [f for f in files if Path(f).suffix not in ALLOWED_SUFFIXES]
    assert not bad, f"file types the competition does not allow: {bad}"

    agent = yaml.load(files["agent.yaml"], Loader=_Include)
    evaluation = yaml.safe_load(files["eval_config.yaml"])["evaluation"]
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                            capture_output=True, text=True).stdout.strip() or "unknown"
    minutes, calls = evaluation["max_time_minutes"], evaluation["max_tool_calls"]

    cells = [code(f"""'''Gemma 4 | {args.name} - packaging notebook

Builds submission.zip for {args.name} (repo commit {commit}) from the files inlined below.
Layout follows flexonafft/gemma-4-budget-aware-coding-agent-v2 (itself from
matterhorn3838/gemma-4-superagent): files inline, configuration checks, reproducible ZIP.
This notebook runs no model inference and submits nothing.

Budget: {minutes} minutes and {calls} tool calls per task, {evaluation['timeout_seconds']} s per command.
The per-task cap is not a guarantee of the global 12-hour limit.
All cells are Python; run them in order.
'''

from pathlib import Path
import hashlib
import os
import zipfile
import yaml

OUTPUT_DIR = Path(os.environ.get('GEMMA_OUTPUT_ROOT', '/kaggle/working'))
if not OUTPUT_DIR.is_dir() and 'GEMMA_OUTPUT_ROOT' not in os.environ:
    OUTPUT_DIR = Path.cwd() / 'gemma4_output'
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
ZIP_PATH = OUTPUT_DIR / 'submission.zip'
FILES = {{}}
""")]
    for rel, text in files.items():
        cells.append(code(f"'''{rel}'''\n\nFILES[{rel!r}] = {literal(text)}\n"))

    cells.append(code(f"""'''Check the single-agent configuration and local includes.'''

class IncludeLoader(yaml.SafeLoader):
    pass

def include(loader, node):
    relative = loader.construct_scalar(node)
    assert relative in FILES, relative
    return FILES[relative] if relative.endswith('.md') else yaml.safe_load(FILES[relative])

IncludeLoader.add_constructor('!include', include)
agent = yaml.load(FILES['agent.yaml'], Loader=IncludeLoader)
evaluation = yaml.safe_load(FILES['eval_config.yaml'])['evaluation']
assert agent['model'] == {agent['model']!r}
assert agent['instruction'] == FILES['prompts/system.md']
assert agent['generate_content_config'] == yaml.safe_load(FILES['configs/sampling.yaml'])
assert set(agent['tools']) == {set(agent['tools'])!r}
assert agent.get('skills', []) == {agent.get('skills', [])!r}
for skill in agent.get('skills', []):
    assert skill + '/SKILL.md' in FILES, skill
assert evaluation == {evaluation!r}
assert set(FILES) == {set(files)!r}
assert all(Path(f).suffix in {sorted(ALLOWED_SUFFIXES)!r} for f in FILES)
print('Configuration checks passed: one agent, {minutes} minutes, {calls} calls, '
      '{evaluation['timeout_seconds']}-second timeout.')
print('Global runtime and leaderboard score require competition evaluation.')
"""))
    cells.append(code("""'''Package the submission files in a reproducible ZIP archive.'''

with zipfile.ZipFile(ZIP_PATH, 'w') as archive:
    for relative, content in sorted(FILES.items()):
        entry = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
        entry.compress_type = zipfile.ZIP_DEFLATED
        entry.external_attr = 0o100644 << 16
        archive.writestr(entry, content.encode('utf-8'))
with zipfile.ZipFile(ZIP_PATH) as archive:
    assert archive.testzip() is None
    assert set(archive.namelist()) == set(FILES)
    for relative, content in FILES.items():
        assert archive.read(relative) == content.encode('utf-8')
print('Submission:', ZIP_PATH)
print('SHA-256:', hashlib.sha256(ZIP_PATH.read_bytes()).hexdigest())
print('Archive files:', sorted(FILES))
print('Official model compilation and leaderboard scoring were not run.')
"""))

    nb = {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python",
                                                     "name": "python3"},
                                      "language_info": {"name": "python"}},
          "nbformat": 4, "nbformat_minor": 5}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{args.name}-package.ipynb"
    out.write_text(json.dumps(nb, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({len(files)} files, {minutes} min / {calls} calls, commit {commit})")


if __name__ == "__main__":
    main()
