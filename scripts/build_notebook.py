#!/usr/bin/env python3
"""Generate the Kaggle evaluation notebook from the current submission/.

The notebook embeds submission/ verbatim, so what runs on Kaggle is always the
config in this repo - there is no second copy to keep in sync. Regenerate and
push it after every change:

    python scripts/build_notebook.py
    kaggle kernels push -p kaggle

It evaluates a fixed subset of the published tasks (kaggle/eval_subset.json) so
runs stay comparable, and writes results, patches, logs and traces into the
notebook's output.

The recipe follows the organisers' starter notebook
(ryanholbrook/getting-started-gemma-4-developer-agent): the same offline
wheelhouse install, the same vLLM startup, the same Evaluator wiring.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUBMISSION = ROOT / "submission"
KAGGLE_DIR = ROOT / "kaggle"
TASKS = ROOT / "data" / "competition" / "tasks.jsonl"
SUBSET_FILE = KAGGLE_DIR / "eval_subset.json"

# The slug must match what the title resolves to, or Kaggle creates a second kernel.
KERNEL_ID = "evangelossoulios/gemma-4-agent-eval"
NOTEBOOK_NAME = "gemma4-agent-eval.ipynb"

# Proportional to the published mix (fastapi 67, rich 48, requests 13, httpx 1).
SUBSET_SHARE = {"fastapi": 10, "rich": 7, "requests": 2, "httpx": 1}

# Preferred smoke-test tasks: fast, and with a known outcome to compare against.
# rich_3905 resolved in both k3 and k4 (84-158 s); requests_7309 finished in ~100 s.
# A smoke run that loses rich_3905 means the change broke something.
SMOKE_PREFERRED = ["rich_3905", "requests_7309", "rich_3296"]


def pick_subset(size_by_repo: dict[str, int]) -> list[str]:
    """Deterministically spread the picks across each repo's sorted task ids."""
    if not TASKS.is_file():
        raise SystemExit(
            f"{TASKS} is missing. Download it first:\n"
            "  kaggle competitions download -c gemma-4-developer-agent "
            "-f tasks.jsonl -p data/competition"
        )
    by_repo: dict[str, list[str]] = {}
    with TASKS.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            prefix = row["instance_id"].split("_")[0]
            by_repo.setdefault(prefix, []).append(row["instance_id"])

    chosen: list[str] = []
    for prefix, count in size_by_repo.items():
        ids = sorted(by_repo.get(prefix, []))
        if not ids:
            continue
        count = min(count, len(ids))
        step = len(ids) / count
        chosen.extend(ids[int(i * step)] for i in range(count))
    return chosen


def read_submission() -> dict[str, str]:
    files = {}
    for path in sorted(SUBMISSION.rglob("*")):
        if path.is_file():
            rel = path.relative_to(SUBMISSION).as_posix()
            files[rel] = path.read_text(encoding="utf-8")
    if "agent.yaml" not in files:
        raise SystemExit("submission/agent.yaml is missing")
    return files


def md(text: str) -> dict:
    return {
        "cell_type": "markdown",
        "metadata": {},
        "source": text.strip().splitlines(keepends=True),
    }


def code(text: str) -> dict:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": text.strip().splitlines(keepends=True),
    }


CELL_PREFLIGHT = r'''
# Preflight: fail in seconds, not after a ten minute wheel install, if the session
# got an accelerator that cannot serve W4A16 weights (needs Ampere or newer, sm80+).
import subprocess
import torch

print(subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,compute_cap',
                      '--format=csv'], capture_output=True, text=True).stdout or 'no nvidia-smi')

count = torch.cuda.device_count() if torch.cuda.is_available() else 0
assert count, 'No GPU in this session. Set the accelerator in the notebook editor.'
caps = [torch.cuda.get_device_capability(i) for i in range(count)]
names = [torch.cuda.get_device_name(i) for i in range(count)]
print(f'{count} GPU(s): {names}, compute capabilities {caps}')
assert min(caps) >= (8, 0), (
    f'{names[0]} (sm{caps[0][0]}{caps[0][1]}) is too old for the W4A16 quantized models. '
    'Switch the accelerator to L4 (ideally 4x L4) in the notebook editor.'
)
print('bf16 supported:', torch.cuda.is_bf16_supported())
'''


CELL_SETUP = r'''
# Offline environment + wheelhouse install (same recipe as the organisers' starter notebook).
import glob
import importlib
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

os.environ['TRANSFORMERS_NO_TF'] = '1'
os.environ['TRANSFORMERS_NO_FLAX'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['VLLM_NO_USAGE_STATS'] = '1'
os.environ['VLLM_WORKER_MULTIPROC_METHOD'] = 'spawn'
os.environ['VLLM_ENGINE_READY_TIMEOUT_S'] = '1200'
os.environ['VLLM_MEMORY_PROFILER_ESTIMATE_CUDAGRAPHS'] = '1'
os.environ['NCCL_DEBUG'] = 'WARN'
os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
os.environ['LITELLM_TELEMETRY'] = 'False'
os.environ['LITELLM_LOG'] = 'WARNING'
os.environ['OPENAI_API_KEY'] = os.environ.get('OPENAI_API_KEY', 'EMPTY')
os.environ['LOCAL_API_KEY'] = os.environ.get('LOCAL_API_KEY', 'EMPTY')
os.environ['PYTORCH_CUDA_ALLOC_CONF'] = 'expandable_segments:True'
os.environ['OTEL_SDK_DISABLED'] = 'true'
os.environ['OTEL_PYTHON_DISABLED'] = 'true'


def configure_logging() -> None:
    for name in (
        'LiteLLM', 'LiteLLM Router', 'LiteLLM Proxy', 'litellm',
        'httpx', 'httpcore', 'openai', 'urllib3',
        'opentelemetry', 'opentelemetry.context',
    ):
        lg = logging.getLogger(name)
        lg.setLevel(logging.WARNING)
        lg.handlers.clear()


configure_logging()

WHEELHOUSE_DIR = Path('/kaggle/input/datasets/metric/gemma-4-developer-agent-wheelhouse')

# Remove broken cutlass .pth hooks if present
for pth_pattern in (
    '/usr/local/lib/python*/dist-packages/*cutlass*.pth',
    '/usr/local/lib/python*/site-packages/*cutlass*.pth',
):
    for pth in glob.glob(pth_pattern):
        try:
            os.unlink(pth)
        except OSError:
            pass

# Restore PEP 440 '+cu128' wheel filenames stripped by Kaggle dataset uploads
tmp_whl = Path('/tmp/wheelhouse')
tmp_whl.mkdir(parents=True, exist_ok=True)
for w in WHEELHOUSE_DIR.glob('*.whl'):
    if 'cutlass' in w.name.lower():
        continue
    target_name = w.name.replace('cu128', '+cu128') if ('cu128' in w.name and '+' not in w.name) else w.name
    target = tmp_whl / target_name
    if not target.exists():
        try:
            os.symlink(w, target)
        except OSError:
            shutil.copyfile(w, target)

wheels = sorted(str(w) for w in tmp_whl.glob('*.whl'))
print(f'Installing {len(wheels)} wheels from {WHEELHOUSE_DIR}...')
subprocess.run(
    [sys.executable, '-m', 'pip', 'install', '-q', '--no-deps', '--force-reinstall', *wheels],
    check=True,
)
importlib.invalidate_caches()
configure_logging()
print('Wheelhouse installation complete.')
'''

CELL_INSTRUMENT = r'''
# The harness traces record timings only - no tool names, no arguments, no results - and the
# per-task logs come back empty. So wrap the tools ourselves: this is the only way to see where
# the turns actually go, when the first edit lands, and whether a verification ever runs.
import functools
import inspect
import time
import swegemma.context as _sctx

TOOL_LOG = []
# Keyed by (variant, task): a task re-run under another variant must not inherit the
# earlier run's call indices, or 'first edit at' reports the previous run's edit.
CURRENT_TASK = {'id': None, 'variant': 'eval'}
_orig_create_tools = getattr(_sctx.SwegemmaContext, '_orig_create_tools', None)     or _sctx.SwegemmaContext.create_tools


def _instrumented_create_tools(self):
    tools = _orig_create_tools(self)
    wrapped = {}
    for name, fn in tools.items():
        def make(name=name, fn=fn):
            @functools.wraps(fn)
            def inner(*args, **kwargs):
                started = time.time()
                error = None
                out = None
                try:
                    out = fn(*args, **kwargs)
                    return out
                except Exception as exc:
                    error = f'{type(exc).__name__}: {exc}'
                    raise
                finally:
                    key = (CURRENT_TASK['variant'], CURRENT_TASK['id'])
                    TOOL_LOG.append({
                        'variant': CURRENT_TASK['variant'],
                        'task': CURRENT_TASK['id'],
                        'call': sum(1 for e in TOOL_LOG
                                    if (e['variant'], e['task']) == key) + 1,
                        'tool': name,
                        'args': str(kwargs or args)[:600],
                        'secs': round(time.time() - started, 1),
                        # 300 chars cut off the actual cause of a pytest collection error,
                        # which is exactly the kind of thing worth reading in full.
                        'result': str(out)[:2000],
                        'error': error,
                    })
            inner.__signature__ = inspect.signature(fn)  # ADK builds its schema from this
            return inner
        wrapped[name] = make()
    return wrapped


try:
    _sctx.SwegemmaContext._orig_create_tools = _orig_create_tools
    _sctx.SwegemmaContext.create_tools = _instrumented_create_tools
    print('tool instrumentation active')
except Exception as exc:  # never let instrumentation kill a run
    print('tool instrumentation DISABLED:', exc)


def tool_summary(task_id, variant=None):
    """What happened in one task: the call sequence, and when the first edit landed."""
    variant = variant or CURRENT_TASK['variant']
    calls = [e for e in TOOL_LOG if e['task'] == task_id and e['variant'] == variant]
    seq = [e['tool'] for e in calls]
    edits = [i + 1 for i, e in enumerate(calls) if e['tool'] in ('edit_file', 'write_file')]
    tests = [i + 1 for i, e in enumerate(calls)
             if e['tool'] == 'run_command' and 'pytest' in e['args']]
    return {
        'task': task_id,
        'calls': len(calls),
        'first_edit_at': edits[0] if edits else None,
        'edits': len(edits),
        'ran_pytest_at': tests[0] if tests else None,
        'sequence': ' '.join(seq),
    }
'''


CELL_SUBMISSION_TEMPLATE = r'''
# Our submission, embedded verbatim from the repo by scripts/build_notebook.py.
import json
import re
import torch

DATA_DIR = Path('/kaggle/input/competitions/gemma-4-developer-agent')
WORKING_DIR = Path('/kaggle/working')
AGENT_DIR = WORKING_DIR / 'submission'

SUBMISSION_FILES = json.loads(r"""__SUBMISSION_JSON__""")

if AGENT_DIR.exists():
    shutil.rmtree(AGENT_DIR)
for rel, text in SUBMISSION_FILES.items():
    path = AGENT_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
print(f'Wrote {len(SUBMISSION_FILES)} files to {AGENT_DIR}:')
for rel in SUBMISSION_FILES:
    print(f'  {rel}')

# The 31B model needs all four L4s. On a smaller accelerator fall back to the 12B
# variant so the run still works - results are then indicative, not comparable.
GPU_COUNT = torch.cuda.device_count() if torch.cuda.is_available() else 0
MODEL_NAME = 'gemma-4-31b-it-qat-w4a16-ct' if GPU_COUNT >= 4 else 'gemma-4-12b-it-qat-w4a16-ct'
print(f'\n{GPU_COUNT} GPU(s) visible -> evaluating with {MODEL_NAME}')
if MODEL_NAME != 'gemma-4-31b-it-qat-w4a16-ct':
    for yaml_path in sorted(AGENT_DIR.rglob('*.yaml')):
        text = yaml_path.read_text(encoding='utf-8')
        patched = re.sub(r'^(\s*model:\s*).*$', rf'\g<1>{MODEL_NAME}', text, flags=re.MULTILINE)
        if patched != text:
            yaml_path.write_text(patched, encoding='utf-8')
            print(f'  switched model in {yaml_path.relative_to(AGENT_DIR)}')
'''

CELL_TASKS_TEMPLATE = r'''
# Fixed task subset: the same tasks every run, so two runs stay comparable.
from swegemma.models import load_tasks

TASKS_PATH = DATA_DIR / 'tasks.jsonl'
GRAPH_DIR = str(DATA_DIR / 'graphs')
EMBEDDINGS_DIR = str(DATA_DIR / 'embeddings')

SUBSET_IDS = __SUBSET_JSON__

all_tasks = load_tasks(str(TASKS_PATH))
by_id = {t.instance_id: t for t in all_tasks}
missing = [i for i in SUBSET_IDS if i not in by_id]
assert not missing, f'tasks.jsonl no longer contains: {missing}'

SAMPLE_TASKS = [by_id[i] for i in SUBSET_IDS]
print(f'{len(SAMPLE_TASKS)} tasks selected out of {len(all_tasks)}:')
for t in SAMPLE_TASKS:
    print(f'  {t.instance_id:20s} {t.repo}')
'''

CELL_SERVER = r'''
# Start vLLM and build the model registry (adapted from the organisers' starter notebook).
import litellm
from adk_submission import VllmConfig, VllmServer, discover_adapters
from adk_submission.discovery import discover_declared_models
from swegemma.config import ALLOWED_ADAPTER_EXTENSIONS

litellm.drop_params = True

MODEL_VLLM_EXTRA_ARGS = {
    'gemma-4-12b-it-qat-w4a16-ct': (
        '--hf-overrides',
        '{"architectures": ["Gemma4ForCausalLM"], "model_type": "gemma4"}',
    ),
}
INFERENCE_API_KEY = os.environ.get('LOCAL_API_KEY', 'EMPTY')

declared_models = discover_declared_models(AGENT_DIR)
assert len(declared_models) == 1, f'Expected exactly 1 declared model, got: {sorted(declared_models)}'
declared_model = next(iter(declared_models))
assert declared_model == MODEL_NAME, f'{declared_model!r} != {MODEL_NAME!r}'

MODEL_PATH = Path(f'/kaggle/input/models/google/gemma-4/other/{declared_model}/2')
assert MODEL_PATH.exists(), f'Model weights not found at {MODEL_PATH}. Attach the model input.'

adapters = discover_adapters(str(AGENT_DIR), adapter_extensions=ALLOWED_ADAPTER_EXTENSIONS)
adapter_map = getattr(adapters, 'adapters', None) or {}
detected_ranks = [r for info in adapter_map.values() if (r := getattr(info, 'rank', None))]

tp_size = 4 if GPU_COUNT >= 4 else (2 if GPU_COUNT >= 2 else 1)
if 'server_instance' in globals() and server_instance is not None:
    server_instance.stop()

vllm_cfg = VllmConfig(
    model=str(MODEL_PATH),
    port=8000,
    host='127.0.0.1',
    tool_call_parser='gemma4',
    reasoning_parser='gemma4',
    max_model_len=32768,
    dtype='bfloat16' if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else 'auto',
    gpu_memory_utilization=0.90,
    enable_auto_tool_choice=True,
    enable_lora=bool(adapter_map),
    max_loras=max(1, len(adapter_map)),
    max_lora_rank=max(detected_ranks) if detected_ranks else 128,
    scheduler_reserve_full_isl=False,
    tensor_parallel_size=tp_size,
    startup_timeout=60 * 20,
    extra_args=MODEL_VLLM_EXTRA_ARGS.get(declared_model, ()),
)
server_instance = VllmServer(vllm_cfg, adapter_manifest=adapters)
server_instance.start()
print(f'vLLM server started on {server_instance.base_url} (tp={tp_size})')

models = server_instance.create_model_registry(
    aliases=[declared_model],
    model_prefix='openai/',
    api_key=INFERENCE_API_KEY,
)
'''

CELL_EVAL = r'''
# Phase 1 (the agent writes a patch) + Phase 2 (the task's tests verify it), task by task.
import asyncio
import concurrent.futures
import time
import yaml
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps._configs import EventsCompactionConfig
from swegemma.config import EvalConfig, build_submission_limits
from swegemma.evaluate import Evaluator


def run_sync(fn, *args, **kwargs):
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


# Our own eval_config.yaml drives the budgets, exactly as it will during scoring.
eval_cfg_path = AGENT_DIR / 'eval_config.yaml'
raw = yaml.safe_load(eval_cfg_path.read_text(encoding='utf-8')) if eval_cfg_path.is_file() else {}
section = (raw or {}).get('evaluation', raw or {})
timeout_seconds = int(section.get('timeout_seconds', 300))
max_tool_calls = int(section.get('max_tool_calls', 100))
max_time_minutes = float(section.get('max_time_minutes', 60.0))
turns_raw = section.get('max_turns', section.get('max_llm_calls'))
max_turns = int(turns_raw) if turns_raw is not None else None
print(f'budgets: {max_time_minutes} min, {max_tool_calls} tool calls, '
      f'{max_turns} turns, {timeout_seconds}s per command')

limits, gen_constraints = build_submission_limits()
RESULTS_DIR = WORKING_DIR / 'results'
PATCH_DIR = RESULTS_DIR / 'patches'
PATCH_DIR.mkdir(parents=True, exist_ok=True)
(RESULTS_DIR / 'gold').mkdir(parents=True, exist_ok=True)

eval_config = EvalConfig(
    tasks_path=TASKS_PATH,
    snapshots_dir=DATA_DIR / 'snapshots',
    results_dir=RESULTS_DIR,
    submission_dir=AGENT_DIR,
    models=models,
    sandbox='subprocess',
    timeout_seconds=timeout_seconds,
    max_time_minutes=max_time_minutes,
    max_tool_calls=max_tool_calls,
    max_turns=max_turns,
    limits=limits,
    generation_constraints=gen_constraints,
    adapter_manifest=adapters,
    context_cache_config=ContextCacheConfig(min_tokens=2048, ttl_seconds=1800, cache_intervals=10),
    events_compaction_config=EventsCompactionConfig(
        compaction_interval=5,
        overlap_size=2,
        token_threshold=14336,
        event_retention_size=5,
    ),
    graph_dir=GRAPH_DIR,
    embeddings_dir=EMBEDDINGS_DIR,
    wheels_dir=DATA_DIR / 'wheels',
    verbose=False,
)

evaluator = Evaluator(eval_config)
rows = []
started = time.time()

for idx, task in enumerate(SAMPLE_TASKS, start=1):
    print(f'[{idx}/{len(SAMPLE_TASKS)}] {task.instance_id} ({task.repo})...', flush=True)
    CURRENT_TASK['id'] = task.instance_id
    result = run_sync(
        evaluator.evaluate_task,
        task=task,
        task_index=idx,
        total_tasks=len(SAMPLE_TASKS),
    )
    patch = (result.agent_patch or '').strip()

    # Save the patch itself, not just its length: comparing it against the task's
    # known-correct patch is free laptop work and says *why* a task failed.
    (PATCH_DIR / f'{task.instance_id}.patch').write_text(patch, encoding='utf-8')
    (RESULTS_DIR / 'gold' / f'{task.instance_id}.patch').write_text(
        task.patch or '', encoding='utf-8')

    rows.append({
        'instance_id': task.instance_id,
        'repo': task.repo,
        'resolved': bool(result.resolved),
        'patch_chars': len(patch),
        'tool_calls': result.tool_calls,
        'duration_s': round(result.duration_seconds, 1),
        'test_exit_code': result.test_exit_code,
        'error': (getattr(result, 'error', '') or '')[:300],
    })
    summary_row = tool_summary(task.instance_id)
    rows[-1].update({k: summary_row[k] for k in ('first_edit_at', 'edits', 'ran_pytest_at')})
    (RESULTS_DIR / 'tools').mkdir(parents=True, exist_ok=True)
    with (RESULTS_DIR / 'tools' / f'{task.instance_id}.json').open('w', encoding='utf-8') as fh:
        json.dump([e for e in TOOL_LOG if e['task'] == task.instance_id], fh, indent=1)
    print('   ', summary_row['sequence'][:160], flush=True)
    with (RESULTS_DIR / 'task_results.jsonl').open('a', encoding='utf-8') as fh:
        fh.write(json.dumps(rows[-1]))
        fh.write(chr(10))
    print(f'  -> resolved={result.resolved} patch_chars={len(patch)} '
          f'tool_calls={result.tool_calls} {result.duration_seconds:.0f}s', flush=True)

print(f'\nwall clock: {(time.time() - started) / 60:.1f} min')
'''

CELL_SUMMARY = r'''
# The number that goes into docs/experiments.md, plus where the failures happened.
import pandas as pd

df = pd.DataFrame(rows)
resolved = int(df['resolved'].sum())
rate = resolved / len(df) if len(df) else 0.0

print(f'resolution rate: {resolved}/{len(df)} = {rate:.3f}')
print(f'one task is worth {1 / len(df):.3f} - differences below that are noise\n')
print('by repo:')
print(df.groupby('repo')['resolved'].agg(['sum', 'count']))
print('\nno patch produced at all:', int((df['patch_chars'] == 0).sum()))
print('patch produced but tests failed:',
      int(((df['patch_chars'] > 0) & (~df['resolved'])).sum()))

summary = {
    'model': MODEL_NAME,
    'gpu_count': GPU_COUNT,
    'tasks': len(df),
    'resolved': resolved,
    'resolution_rate': rate,
    'budgets': {
        'max_time_minutes': max_time_minutes,
        'max_tool_calls': max_tool_calls,
        'max_turns': max_turns,
        'timeout_seconds': timeout_seconds,
    },
    'rows': rows,
}
(WORKING_DIR / 'eval_summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
df.to_csv(WORKING_DIR / 'eval_results.csv', index=False)
print(f'\nwrote eval_summary.json and eval_results.csv; '
      f'patches, logs and traces are under {RESULTS_DIR}')
display(df)
'''


def build_notebook(files: dict[str, str], subset: list[str]) -> dict:
    submission_cell = CELL_SUBMISSION_TEMPLATE.replace(
        "__SUBMISSION_JSON__", json.dumps(files, indent=1)
    )
    tasks_cell = CELL_TASKS_TEMPLATE.replace("__SUBSET_JSON__", json.dumps(subset, indent=4))
    cells = [
        md(
            "# Gemma 4 Developer Agent - evaluation run\n"
            "\n"
            "Runs the agent config from the repo against a fixed subset of the published tasks\n"
            "and reports the resolution rate. Generated by `scripts/build_notebook.py` - change\n"
            "the submission in the repo and regenerate; do not edit this notebook in place.\n"
        ),
        md("## 1. Preflight: is this accelerator usable?"),
        code(CELL_PREFLIGHT),
        md("## 2. Offline environment and wheelhouse"),
        code(CELL_SETUP),
        md("## 2b. Tool instrumentation"),
        code(CELL_INSTRUMENT),
        md("## 3. The submission under test"),
        code(submission_cell),
        md("## 4. Fixed task subset"),
        code(tasks_cell),
        md("## 5. Start vLLM"),
        code(CELL_SERVER),
        md("## 6. Evaluate"),
        code(CELL_EVAL),
        md("## 7. Summary"),
        code(CELL_SUMMARY),
    ]
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11.13"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def kernel_metadata() -> dict:
    return {
        "id": KERNEL_ID,
        "title": "Gemma 4 Agent eval",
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
        # Pinned to the organisers' starter image. Kaggle's current default runs
        # Python 3.13, and every wheel in the wheelhouse is cp312, so without this
        # pin the install fails with "not a supported wheel on this platform".
        "docker_image": (
            "gcr.io/kaggle-private-byod/python@sha256:"
            "37c64f7dd9c54116ecd1bcc88817c5469b88387388fade02bfa8bf3fc647d461"
        ),
        # Documented shapes only. "NvidiaL4x4" is not one: Kaggle silently
        # substituted NvidiaTeslaT4, whose Turing cards cannot run the W4A16
        # quantized weights. Pick 4x L4 in the editor if the UI offers it.
        "machine_shape": "NvidiaL4",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--resubset",
        action="store_true",
        help="re-pick the task subset (this invalidates comparisons with earlier runs)",
    )
    parser.add_argument(
        "--smoke",
        type=int,
        metavar="N",
        help=(
            "only evaluate the first N tasks: a cheap sanity check that a prompt change "
            "did not break the agent loop, before spending ~3 h on the full subset"
        ),
    )
    args = parser.parse_args()

    KAGGLE_DIR.mkdir(exist_ok=True)
    if args.resubset or not SUBSET_FILE.is_file():
        subset = pick_subset(SUBSET_SHARE)
        SUBSET_FILE.write_text(json.dumps(subset, indent=2) + "\n", encoding="utf-8")
        print(f"picked {len(subset)} tasks -> {SUBSET_FILE.relative_to(ROOT)}")
    else:
        subset = json.loads(SUBSET_FILE.read_text(encoding="utf-8"))

    if args.smoke:
        preferred = [t for t in SMOKE_PREFERRED if t in subset]
        rest = [t for t in subset if t not in preferred]
        subset = (preferred + rest)[: args.smoke]
        print(f"SMOKE TEST: {subset} - not a measurement")

    files = read_submission()
    notebook = build_notebook(files, subset)
    (KAGGLE_DIR / NOTEBOOK_NAME).write_text(
        json.dumps(notebook, indent=1) + "\n", encoding="utf-8"
    )
    (KAGGLE_DIR / "kernel-metadata.json").write_text(
        json.dumps(kernel_metadata(), indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote kaggle/{NOTEBOOK_NAME} ({len(files)} submission files, {len(subset)} tasks)")
    print("push it with:  .venv/Scripts/kaggle.exe kernels push -p kaggle")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
