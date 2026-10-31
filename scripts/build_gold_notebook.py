"""Build kaggle/gold/: a CPU notebook that grades every public task's GOLD patch.

It answers one question before any agent is measured locally: if the agent wrote the reference
patch, would our local sandbox pass it? Under the plain subprocess sandbox the answer is yes for
only 52 of 129 tasks (fastapi 10 of 67). The scorer-like sandbox in scripts/scorer_sandbox.py
should reach 127; the last two cannot pass anywhere (their required tests skip each other).

It runs on the same pinned image as the eval notebook, so a pass here means the agent eval's
sandbox is right too. No model, no GPU quota. Push with:
    .venv/Scripts/kaggle.exe kernels push -p kaggle/gold
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import scorer_sandbox  # noqa: E402
from build_notebook import code, kernel_metadata, md  # noqa: E402

OUT_DIR = ROOT / "kaggle" / "gold"
KERNEL_ID = "evangelossoulios/gemma-4-gold-check"
NOTEBOOK_NAME = "gemma4-gold-check.ipynb"

CELL_INSTALL = r'''
# The harness without the CUDA wheels: grading gold patches needs no model.
import glob
import importlib
import logging
import os
import subprocess
import sys
from pathlib import Path

WHEELHOUSE = Path(glob.glob('/kaggle/input/**/adk_submission-*.whl', recursive=True)[0]).parent
TAG = f'cp{sys.version_info.major}{sys.version_info.minor}'


def fits_here(w):
    py, abi, plat = w.name[:-4].split('-')[-3:]
    if plat != 'any' and 'linux' not in plat:
        return False
    if abi == 'abi3':
        return int(py.split('.')[0][2:]) <= int(TAG[2:])
    return any(t.startswith('py3') for t in py.split('.')) or TAG in py.split('.')


tmp = Path('/tmp/wheelhouse')
tmp.mkdir(exist_ok=True)
for w in WHEELHOUSE.glob('*.whl'):   # Kaggle strips '+cu128' from wheel names
    name = w.name.replace('cu128', '+cu128') if ('cu128' in w.name and '+' not in w.name) else w.name
    if not (tmp / name).exists():
        os.symlink(w, tmp / name)
small = [str(w) for w in tmp.glob('*.whl')
         if w.stat().st_size < 50 * 1024**2 and 'cutlass' not in w.name.lower() and fits_here(w)]
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '--no-deps', *small], check=True)
importlib.invalidate_caches()
logging.getLogger().setLevel(logging.ERROR)
print(f'{len(small)} wheels installed on {TAG}')
'''

CELL_RUN_TEMPLATE = r'''
# An Evaluator whose agent phase returns the reference patch, graded by the real verification.
import asyncio
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
from adk_eval_core.tracing import SessionTrace
from swegemma.config import EvalConfig
from swegemma.evaluate import Evaluator
from swegemma.models import load_tasks

ONLY = __ONLY_JSON__   # empty = all tasks


class GoldEvaluator(Evaluator):
    async def _run_agent_sandbox(self, task, snapshot_path, task_index, total_tasks, **kwargs):
        return task.patch, None, SessionTrace()


tasks = load_tasks(SCORER_COMP / 'tasks.jsonl')
if ONLY:
    tasks = [t for t in tasks if t.instance_id in set(ONLY)]
cfg = EvalConfig(tasks_path=SCORER_COMP / 'tasks.jsonl', snapshots_dir=SCORER_COMP / 'snapshots',
                 results_dir=Path('/kaggle/working/results_gold'), submission_dir=Path('/kaggle/working'),
                 models=None, sandbox='subprocess', wheels_dir=SCORER_COMP / 'wheels',
                 graph_dir=str(SCORER_COMP / 'graphs'), embeddings_dir=str(SCORER_COMP / 'embeddings'),
                 timeout_seconds=300, display_mode='quiet')
ev = use_scorer_sandbox(GoldEvaluator(cfg), timeout_seconds=300)
pool = ThreadPoolExecutor(max_workers=1)   # Jupyter already runs an event loop
rows, t0 = [], time.time()
for i, task in enumerate(tasks, 1):
    SCORER_TASK['id'] = task.instance_id
    try:
        res = pool.submit(asyncio.run, ev.evaluate_task(task=task)).result()
        rows.append(dict(instance_id=task.instance_id, repo=task.repo, resolved=bool(res.resolved),
                         exit_code=res.test_exit_code, error=(res.error or '')[:200]))
    except Exception as e:
        rows.append(dict(instance_id=task.instance_id, repo=task.repo, resolved=False,
                         exit_code=-1, error=repr(e)[:200]))
    if i % 10 == 0 or i == len(tasks):
        print(f'{i}/{len(tasks)} resolved={sum(r["resolved"] for r in rows)} '
              f'({time.time() - t0:.0f}s)', flush=True)

gold = pd.DataFrame(rows)
gold['environment'] = gold.instance_id.map(lambda t: ' '.join(SCORER_PICKS.get(t, [])))
gold.to_csv('/kaggle/working/gold_patch_check.csv', index=False)
'''

CELL_SUMMARY = r'''
# Per repo, and against the reference notebook's own result where it ships one.
summary = gold.groupby('repo').resolved.agg(['sum', 'count'])
summary.loc['total'] = summary.sum()
print(summary)
theirs_csv = glob.glob('/kaggle/input/**/gold_patch_check.csv', recursive=True)
if theirs_csv:
    theirs = pd.read_csv(theirs_csv[0])[['instance_id', 'gold_passes_scorer_like']]
    both = gold.merge(theirs, on='instance_id', how='left')
    diff = both[both.resolved != both.gold_passes_scorer_like]
    print(f'\nDisagreements with the reference notebook: {len(diff)}')
    if len(diff):
        print(diff[['instance_id', 'resolved', 'gold_passes_scorer_like', 'error']].to_string(index=False))
print('\nStill failing:')
print(gold.loc[~gold.resolved, ['instance_id', 'exit_code', 'error']].to_string(index=False))
'''


def build(only: list[str]) -> dict:
    cells = [
        md(
            "# Gold-patch check for the scorer-like sandbox\n\n"
            "Grades every public task's reference patch in the sandbox our agent eval uses.\n"
            "Target: 127 of 129 (the last two cannot pass anywhere). Generated by\n"
            "`scripts/build_gold_notebook.py`; the sandbox code is `scripts/scorer_sandbox.py`."
        ),
        code(CELL_INSTALL),
        code(scorer_sandbox.CELL),
        code(CELL_RUN_TEMPLATE.replace("__ONLY_JSON__", json.dumps(only))),
        code(CELL_SUMMARY),
    ]
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.12"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", metavar="IDS", help="comma-separated task ids (default: all 129)")
    a = ap.parse_args()
    only = [t.strip() for t in a.only.split(",") if t.strip()] if a.only else []

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / NOTEBOOK_NAME).write_text(json.dumps(build(only), indent=1) + "\n", encoding="utf-8")
    meta = kernel_metadata()
    meta.update({
        "id": KERNEL_ID,
        "title": "Gemma 4 gold check",
        "code_file": NOTEBOOK_NAME,
        "enable_gpu": False,
        "keywords": [],
        "model_sources": [],
        "dataset_sources": ["metric/gemma-4-developer-agent-wheelhouse", *scorer_sandbox.DATASETS],
    })
    meta.pop("machine_shape", None)
    (OUT_DIR / "kernel-metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"wrote kaggle/gold/{NOTEBOOK_NAME} ({len(only) or 'all'} tasks)")
    print("push it with:  .venv/Scripts/kaggle.exe kernels push -p kaggle/gold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
