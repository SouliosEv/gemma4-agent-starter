#!/usr/bin/env python3
"""Generate the interactive lab notebook for cheap prompt iteration on Kaggle.

The eval notebook (scripts/build_notebook.py) pays the fixed startup cost on
every run: about a minute of wheel installs plus six minutes loading 31B across
four L4s. That is fine for a measurement, wasteful for iteration.

This notebook is meant to be run *interactively* in the Kaggle editor: cells 1-5
install everything and start vLLM once, and cell 7 defines `run_variant()`, so
trying another prompt means editing one cell and re-running it - no reload.

    python scripts/build_lab_notebook.py
    kaggle kernels push -p kaggle/lab

Quota warning: an interactive session bills GPU time continuously, including
while you think. Close it when you stop working. Batch runs bill only execution.

Cells are imported from build_notebook so the lab and the measurement share one
definition of the environment, the server and the submission under test.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_notebook import (  # noqa: E402  (path set above)
    CELL_INSTRUMENT,
    CELL_PREFLIGHT,
    CELL_SERVER,
    CELL_SETUP,
    CELL_SUBMISSION_TEMPLATE,
    code,
    md,
    read_submission,
)

ROOT = Path(__file__).resolve().parent.parent
LAB_DIR = ROOT / "kaggle" / "lab"
KERNEL_ID = "evangelossoulios/gemma-4-agent-lab"
NOTEBOOK_NAME = "gemma-4-agent-lab.ipynb"

CELL_TASKS = r'''
# Every published task, so a variant can be pointed at any subset.
from swegemma.models import load_tasks

TASKS_PATH = DATA_DIR / 'tasks.jsonl'
GRAPH_DIR = str(DATA_DIR / 'graphs')
EMBEDDINGS_DIR = str(DATA_DIR / 'embeddings')

ALL_TASKS = load_tasks(str(TASKS_PATH))
BY_ID = {t.instance_id: t for t in ALL_TASKS}
print(f'{len(ALL_TASKS)} tasks available')

# Fast, well-understood tasks for iteration. rich_3905 resolved in both k3 and
# k4; requests_7309 always patches the right file without resolving; rich_3296
# and fastapi_14482 finish in about three minutes.
QUICK = ['rich_3905', 'requests_7309', 'rich_3296', 'fastapi_14482']
print('QUICK =', QUICK)
'''

CELL_LAB = r'''
# The lab harness. Run this once; then edit and re-run the experiment cell below
# as often as you like - the vLLM server above stays up.
import asyncio
import concurrent.futures
import json
import shutil
import time
import pandas as pd
import yaml
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps._configs import EventsCompactionConfig
from swegemma.config import EvalConfig, build_submission_limits
from swegemma.evaluate import Evaluator

LAB_DIR = WORKING_DIR / 'lab'
LAB_DIR.mkdir(parents=True, exist_ok=True)
LIMITS, GEN_CONSTRAINTS = build_submission_limits()


def _run_sync(fn, *args, **kwargs):
    def call():
        return fn(*args, **kwargs)

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None and loop.is_running():
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(lambda: asyncio.run(call())).result()
    return asyncio.run(call())


def run_variant(name, task_ids=None, prompt=None, budgets=None, concurrency=1):
    """Evaluate one config variant.

    name        label for the results directory
    task_ids    which tasks to run (defaults to QUICK)
    prompt      replacement text for prompts/system.md, or None to keep the repo's
    budgets     dict overriding eval_config, e.g. {'max_time_minutes': 6}
    """
    task_ids = task_ids or QUICK
    variant_dir = LAB_DIR / name
    if variant_dir.exists():
        shutil.rmtree(variant_dir)
    shutil.copytree(AGENT_DIR, variant_dir / 'submission')
    sub = variant_dir / 'submission'

    if prompt is not None:
        (sub / 'prompts' / 'system.md').write_text(prompt, encoding='utf-8')

    cfg = yaml.safe_load((sub / 'eval_config.yaml').read_text(encoding='utf-8')) or {}
    section = dict(cfg.get('evaluation', cfg))
    section.update(budgets or {})
    (sub / 'eval_config.yaml').write_text(
        yaml.safe_dump({'evaluation': section}), encoding='utf-8')
    print(f'[{name}] budgets: {section}')

    results_dir = variant_dir / 'results'
    patches = results_dir / 'patches'
    patches.mkdir(parents=True, exist_ok=True)
    (results_dir / 'gold').mkdir(parents=True, exist_ok=True)

    evaluator = Evaluator(EvalConfig(
        tasks_path=TASKS_PATH,
        snapshots_dir=DATA_DIR / 'snapshots',
        results_dir=results_dir,
        submission_dir=sub,
        models=models,
        sandbox='subprocess',
        timeout_seconds=int(section.get('timeout_seconds', 60)),
        max_time_minutes=float(section.get('max_time_minutes', 4.5)),
        max_tool_calls=int(section.get('max_tool_calls', 40)),
        max_turns=int(section.get('max_turns', 80)),
        limits=LIMITS,
        generation_constraints=GEN_CONSTRAINTS,
        adapter_manifest=adapters,
        context_cache_config=ContextCacheConfig(
            min_tokens=2048, ttl_seconds=1800, cache_intervals=10),
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=5, overlap_size=2,
            token_threshold=14336, event_retention_size=5),
        graph_dir=GRAPH_DIR,
        embeddings_dir=EMBEDDINGS_DIR,
        wheels_dir=DATA_DIR / 'wheels',
        concurrency=concurrency,
        verbose=False,
    ))

    rows = []
    started = time.time()
    for idx, tid in enumerate(task_ids, start=1):
        task = BY_ID[tid]
        print(f'[{name}] {idx}/{len(task_ids)} {tid}...', flush=True)
        CURRENT_TASK['id'] = tid
        CURRENT_TASK['variant'] = name
        result = _run_sync(evaluator.evaluate_task,
                           task=task, task_index=idx, total_tasks=len(task_ids))
        patch = (result.agent_patch or '').strip()
        (patches / f'{tid}.patch').write_text(patch, encoding='utf-8')
        (results_dir / 'gold' / f'{tid}.patch').write_text(task.patch or '', encoding='utf-8')
        summary = tool_summary(tid, name)
        rows.append({
            'variant': name, 'task': tid, 'resolved': bool(result.resolved),
            'patch_chars': len(patch), 'tool_calls': result.tool_calls,
            'first_edit_at': summary['first_edit_at'], 'edits': summary['edits'],
            'ran_pytest_at': summary['ran_pytest_at'],
            'secs': round(result.duration_seconds, 1),
            'error': (getattr(result, 'error', '') or '')[:60],
        })
        (results_dir / 'tools').mkdir(parents=True, exist_ok=True)
        (results_dir / 'tools' / f'{tid}.json').write_text(
            json.dumps([e for e in TOOL_LOG
                        if e['task'] == tid and e['variant'] == name], indent=1), encoding='utf-8')
        print('   ', summary['sequence'][:160], flush=True)
        print(f"   -> resolved={result.resolved} patch={len(patch)} "
              f"calls={result.tool_calls} {result.duration_seconds:.0f}s", flush=True)

    df = pd.DataFrame(rows)
    print(f"[{name}] {int(df['resolved'].sum())}/{len(df)} resolved "
          f"in {(time.time() - started) / 60:.1f} min")
    return df


def scratch_check(name):
    """Did the agent write anything into /workspace that is not source?"""
    import re
    out = []
    for p in sorted((LAB_DIR / name / 'results' / 'patches').glob('*.patch')):
        files = sorted(set(re.findall(r'^\+\+\+ b/(.+?)\s*$', p.read_text(encoding='utf-8'), re.M)))
        junk = [f for f in files if re.search(r'(^|/)(repro|reproduce|scratch|tmp_|debug)', f, re.I)]
        out.append({'task': p.stem, 'files': files, 'scratch': junk})
    return pd.DataFrame(out)


def tool_trace(name, task_id):
    """Every tool call of one task: what was run, how long it took, what came back."""
    path = LAB_DIR / name / 'results' / 'tools' / f'{task_id}.json'
    return pd.DataFrame(json.loads(path.read_text(encoding='utf-8')))


print('ready: run_variant(name, task_ids, prompt, budgets, concurrency)')
print('       scratch_check(name), tool_trace(name, task_id)')
'''

CELL_EXPERIMENT = r'''
# ---- EDIT AND RE-RUN THIS CELL ----------------------------------------------
# The server above stays loaded, so an iteration costs only task time.
#
#   baseline = run_variant('baseline', task_ids=QUICK[:2])
#
#   variant = run_variant(
#       'longer_budget',
#       task_ids=QUICK[:2],
#       budgets={'max_time_minutes': 6},
#   )
#
#   new_prompt = (AGENT_DIR / 'prompts' / 'system.md').read_text(encoding='utf-8')
#   new_prompt = new_prompt.replace('about eight turns', 'about five turns')
#   variant = run_variant('fewer_search_turns', task_ids=QUICK[:2], prompt=new_prompt)
#
# Then inspect: scratch_check('fewer_search_turns')

baseline = run_variant('baseline', task_ids=QUICK[:1])
display(baseline)
display(scratch_check('baseline'))
'''


def kernel_metadata() -> dict:
    return {
        "id": KERNEL_ID,
        "title": "Gemma 4 Agent lab",
        "code_file": NOTEBOOK_NAME,
        "language": "python",
        "kernel_type": "notebook",
        "is_private": True,
        "enable_gpu": True,
        "enable_tpu": False,
        "enable_internet": False,
        "keywords": ["gpu"],
        "dataset_sources": ["metric/gemma-4-developer-agent-wheelhouse"],
        "kernel_sources": [],
        "competition_sources": ["gemma-4-developer-agent"],
        "model_sources": [
            "google/gemma-4/Other/gemma-4-31b-it-qat-w4a16-ct/2",
            "google/gemma-4/Other/gemma-4-12b-it-qat-w4a16-ct/2",
        ],
        "docker_image": (
            "gcr.io/kaggle-private-byod/python@sha256:"
            "37c64f7dd9c54116ecd1bcc88817c5469b88387388fade02bfa8bf3fc647d461"
        ),
        "machine_shape": "NvidiaL4",
    }


def main() -> int:
    files = read_submission()
    submission_cell = CELL_SUBMISSION_TEMPLATE.replace(
        "__SUBMISSION_JSON__", json.dumps(files, indent=1)
    )
    cells = [
        md(
            "# Gemma 4 Agent - interactive lab\n"
            "\n"
            "Run cells 1-5 once; they install the wheelhouse and start vLLM. Then edit and\n"
            "re-run only the last cell to try a prompt or a budget - the model stays loaded,\n"
            "so an iteration costs task time only.\n"
            "\n"
            "**Close the session when you stop working:** an interactive session bills GPU\n"
            "quota continuously, a batch run only bills execution.\n"
            "\n"
            "Generated by `scripts/build_lab_notebook.py`. Measurements that go into the\n"
            "experiment log belong in the eval notebook, not here.\n"
        ),
        md("## 1. Preflight"),
        code(CELL_PREFLIGHT),
        md("## 2. Environment and wheelhouse"),
        code(CELL_SETUP),
        md("## 2b. Tool instrumentation"),
        code(CELL_INSTRUMENT),
        md("## 3. The submission from the repo (the starting point for variants)"),
        code(submission_cell),
        md("## 4. Tasks"),
        code(CELL_TASKS),
        md("## 5. Start vLLM (once per session)"),
        code(CELL_SERVER),
        md("## 6. Lab harness"),
        code(CELL_LAB),
        md("## 7. Experiment - edit and re-run this one"),
        code(CELL_EXPERIMENT),
    ]
    notebook = {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11.13"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }

    LAB_DIR.mkdir(parents=True, exist_ok=True)
    (LAB_DIR / NOTEBOOK_NAME).write_text(json.dumps(notebook, indent=1) + "\n", encoding="utf-8")
    (LAB_DIR / "kernel-metadata.json").write_text(
        json.dumps(kernel_metadata(), indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote kaggle/lab/{NOTEBOOK_NAME}")
    print("push once with:  .venv/Scripts/kaggle.exe kernels push -p kaggle/lab")
    print("then open it in the Kaggle editor and work interactively")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
