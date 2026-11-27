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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scorer_sandbox  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SUBMISSION = ROOT / "submission"
KAGGLE_DIR = ROOT / "kaggle"
TASKS = ROOT / "data" / "competition" / "tasks.jsonl"
SUBSET_FILE = KAGGLE_DIR / "eval_subset.json"
# Prompt variants that are under test but NOT part of the submission zip.
EXTRA_PROMPTS = ROOT / "experiments" / "prompts"

# The slug must match what the title resolves to, or Kaggle creates a second kernel.
KERNEL_ID = "evangelossoulios/gemma-4-agent-eval"
NOTEBOOK_NAME = "gemma4-agent-eval.ipynb"

# Proportional to the published mix (fastapi 67, rich 48, requests 13, httpx 1).
SUBSET_SHARE = {"fastapi": 10, "rich": 7, "requests": 2, "httpx": 1}

# --- local runs in WSL (docs/local_lab.md). The notebook is written to local/ and run on the
# laptop's GPU against /kaggle/input as laid out by scripts/local_lab_setup.py; results go
# straight to runs/<run-name>/, where show_task.py and the analysis scripts read them.
LOCAL_DIR = ROOT / "local"
MODELS = {
    "31b": "gemma-4-31b-it-qat-w4a16-ct",
    "12b": "gemma-4-12b-it-qat-w4a16-ct",
    "e4b": "gemma-4-e4b-it-qat-w4a16-ct",
    "e2b": "gemma-4-e2b-it-qat-w4a16-ct",
}
# Memory only, not behaviour: one agent runs at a time, and the agent never sends images or
# audio, so vLLM need not reserve room for 256 sequences or profile the multimodal encoders.
# E4B on the 12 GB laptop card (2026-11-09): weights 9,21 GiB, a full 32768-token context needs
# 0,6 GiB of KV cache; 0.85 left exactly 0,6 GiB and vLLM refused, so the default is 0.90.
# Do NOT add "video": 0 - with every modality at 0 vLLM 0.19.1 switches to text-only mode, and for
# Gemma 4 that mode reported -3,58 GiB of KV cache memory at 0.90 on an empty GPU (and a stale
# torch.compile cache from the multimodal mode crashed it with 'NoneType' has no attribute 'size').
LOCAL_VLLM_ARGS = ["--max-num-seqs", "4",
                   "--limit-mm-per-prompt", '{"image": 0, "audio": 0}']


def wsl_path(path: Path) -> str:
    """The path as WSL sees it: C:\\Development\\x -> /mnt/c/Development/x."""
    path = path.resolve()
    if path.drive.endswith(":"):
        return f"/mnt/{path.drive[0].lower()}{path.as_posix()[2:]}"
    return path.as_posix()


def model_name(value: str | None) -> str | None:
    if value is None:
        return None
    if value in MODELS.values():
        return value
    if value.lower() in MODELS:
        return MODELS[value.lower()]
    raise SystemExit(f"--model {value}: use one of {', '.join(MODELS)} or a full model name")


def add_model_and_local_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--model",
        metavar="NAME",
        help="run this base model instead of the one agent.yaml declares: 31b, 12b, e4b, e2b",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="build for the WSL lab on the laptop (docs/local_lab.md) instead of Kaggle",
    )
    parser.add_argument(
        "--run-name",
        metavar="NAME",
        help="--local: results go to runs/NAME/ and the notebook to local/NAME.ipynb "
             "(default: local_<model>_<date>_<time>)",
    )
    parser.add_argument(
        "--gpu-util",
        type=float,
        default=0.90,
        help="--local: vLLM's share of GPU memory (default 0.90; Windows keeps part of the "
             "card for the display, so 0.88 if vLLM reports too little free memory)",
    )
    parser.add_argument(
        "--vllm-arg",
        action="append",
        metavar="ARG",
        help="--local: one extra vLLM flag or value, repeatable, e.g. --vllm-arg=--enforce-eager",
    )


def local_config(args: argparse.Namespace, kind: str) -> tuple[dict | None, str | None]:
    """The build_notebook(local=...) dict and the run name, or (None, None) for Kaggle."""
    if not args.local:
        return None, None
    import datetime

    short = next((k for k, v in MODELS.items() if v == model_name(args.model)), "declared")
    run = args.run_name or (
        f"local_{kind}_{short}_{datetime.datetime.now():%Y%m%d_%H%M}")
    return {
        "working_dir": wsl_path(ROOT / "runs" / run),
        "gpu_util": args.gpu_util,
        "vllm_args": [*LOCAL_VLLM_ARGS, *(args.vllm_arg or [])],
    }, run


# Preferred smoke-test tasks: fast, and with a known outcome to compare against.
# rich_3905 resolved in k3, k4 and k10 (84-158 s); rich_2725 resolved in k10 (189 s);
# requests_7309 finished in ~100-160 s. A smoke run that loses rich_3905 or rich_2725
# means the change broke something.
SMOKE_PREFERRED = ["rich_3905", "rich_2725", "requests_7309", "rich_3296"]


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


def read_extra_prompts() -> dict[str, str]:
    """Prompt variants under test that are NOT shipped in submission.zip."""
    if not EXTRA_PROMPTS.is_dir():
        return {}
    return {
        f.name: f.read_text(encoding="utf-8")
        for f in sorted(EXTRA_PROMPTS.glob("*.md"))
    }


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
import time
import torch

NOTEBOOK_T0 = time.time()  # the deadline guard in the eval cell counts from here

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
import re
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


# Skill tools come from ADK's SkillToolset, not from create_tools, so wrap them at class
# level before the agent is compiled; swegemma's own wrapper then calls through this one.
def _instrument_skill_tool(cls):
    orig = getattr(cls, '_orig_run_async', None) or cls.run_async

    async def run_async(self, *, args, tool_context):
        started = time.time()
        error = None
        out = None
        try:
            out = await orig(self, args=args, tool_context=tool_context)
            return out
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            key = (CURRENT_TASK['variant'], CURRENT_TASK['id'])
            TOOL_LOG.append({
                'variant': CURRENT_TASK['variant'],
                'task': CURRENT_TASK['id'],
                'call': sum(1 for e in TOOL_LOG if (e['variant'], e['task']) == key) + 1,
                'tool': self.name,
                'args': str(args)[:600],
                'secs': round(time.time() - started, 1),
                'result': str(out)[:3000],
                'error': error,
            })

    cls._orig_run_async = orig
    cls.run_async = run_async


try:
    from google.adk.tools import skill_toolset as _skt
    for _cls in (_skt.RunSkillScriptTool, _skt.LoadSkillTool,
                 _skt.LoadSkillResourceTool, _skt.ListSkillsTool):
        _instrument_skill_tool(_cls)
    print('skill tool instrumentation active')
except Exception as exc:
    print('skill tool instrumentation DISABLED:', exc)


def tool_summary(task_id, variant=None):
    """What happened in one task: the call sequence, and when the first edit landed."""
    variant = variant or CURRENT_TASK['variant']
    calls = [e for e in TOOL_LOG if e['task'] == task_id and e['variant'] == variant]
    seq = [('skill:' + m.group(1)) if e['tool'] == 'run_skill_script'
           and (m := re.search(r"scripts/(\w+)\.py", e['args'])) else e['tool']
           for e in calls]
    edits = [i + 1 for i, e in enumerate(calls) if e['tool'] in ('edit_file', 'write_file')]
    tests = [i + 1 for i, e in enumerate(calls)
             if (e['tool'] == 'run_command' and 'pytest' in e['args'])
             or (e['tool'] == 'run_skill_script' and 'baseline.py' in e['args'])]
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
WORKING_DIR = Path(__WORKING_DIR__)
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

# The model agent.yaml declares, unless the builder forced another one (--model). The 31B model
# needs all four L4s; on a smaller accelerator it falls back to the 12B variant so the run still
# works - results are then indicative, not comparable.
FORCE_MODEL = __FORCE_MODEL__
GPU_COUNT = torch.cuda.device_count() if torch.cuda.is_available() else 0
# k31: agent.yaml may be a SequentialAgent without a model of its own; the model then sits in
# the sub-agent YAMLs. Every agent must declare the same one, so the first match is the model.
DECLARED_MODEL = next(
    m.group(1).strip('"\'')
    for rel in ['agent.yaml'] + sorted(r for r in SUBMISSION_FILES if r.endswith('.yaml'))
    for m in [re.search(r'^\s*model:\s*([^\s#]+)', SUBMISSION_FILES[rel], flags=re.MULTILINE)]
    if m)
if FORCE_MODEL:
    MODEL_NAME = FORCE_MODEL
elif DECLARED_MODEL == 'gemma-4-31b-it-qat-w4a16-ct' and GPU_COUNT < 4:
    MODEL_NAME = 'gemma-4-12b-it-qat-w4a16-ct'
else:
    MODEL_NAME = DECLARED_MODEL
print(f'\n{GPU_COUNT} GPU(s) visible, agent.yaml declares {DECLARED_MODEL} '
      f'-> evaluating with {MODEL_NAME}')
if MODEL_NAME != DECLARED_MODEL:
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
# Local runs only (scripts/build_notebook.py --local): flags that change memory use, not behaviour.
LOCAL_VLLM_ARGS = __LOCAL_VLLM_ARGS__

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
    gpu_memory_utilization=__GPU_UTIL__,
    enable_auto_tool_choice=True,
    enable_lora=bool(adapter_map),
    max_loras=max(1, len(adapter_map)),
    max_lora_rank=max(detected_ranks) if detected_ranks else 128,
    scheduler_reserve_full_isl=False,
    tensor_parallel_size=tp_size,
    startup_timeout=60 * 20,
    extra_args=[*MODEL_VLLM_EXTRA_ARGS.get(declared_model, ()), *LOCAL_VLLM_ARGS],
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

CELL_ARMS_TEMPLATE = r'''
# The arms of this run. Every arm sees the SAME tasks in the SAME session, so the
# comparison is paired task by task and the vLLM startup is paid once.
#
# Why these four: our sampling.yaml set `thinking_config: {include_thoughts: false}` and
# no thinking_budget. adk_submission's validate_config then fills the budget from the
# organisers' defaults, so the config we have been running all along resolves to
#   max_output_tokens=4096, thinking_budget=4096, include_thoughts=False
# i.e. the whole output budget is nominally reserved for thinking, and
# resolvers/generation.py strips that thinking out of the reply AND deletes it from the
# history on every later request. The agent has been reasoning and then losing the
# reasoning immediately, which is the best available explanation for why it cannot keep
# a plan, repeats reads, and so rarely commits to an edit.
import yaml

EXTRA_PROMPT_FILES = json.loads(r"""__EXTRA_PROMPTS_JSON__""")
BASE_PROMPT = SUBMISSION_FILES['prompts/system.md']

_SAMPLING_BASE = {'temperature': 0.2, 'top_p': 0.95, 'top_k': 40}

# k10 onwards: run the submission exactly as built, so the arm cannot drift from what we ship.
BASE_SAMPLING = yaml.safe_load(SUBMISSION_FILES['configs/sampling.yaml'])

ARMS = [
    {
        'name': 'as_built',
        'why': 'the submission exactly as built from submission/',
        'prompt': BASE_PROMPT,
        'sampling': BASE_SAMPLING,
    },
    {
        'name': 'A_current',
        'why': 'exactly what k7/k8 ran - re-measured here to control for run-to-run variance',
        'prompt': BASE_PROMPT,
        'sampling': {**_SAMPLING_BASE, 'max_output_tokens': 4096,
                     'thinking_config': {'include_thoughts': False}},
    },
    {
        'name': 'B_think_on',
        'why': 'the organisers default shape: thinking kept, and room left for the answer',
        'prompt': BASE_PROMPT,
        'sampling': {**_SAMPLING_BASE, 'max_output_tokens': 16384,
                     'thinking_config': {'thinking_budget': 4096, 'include_thoughts': True}},
    },
    {
        'name': 'C_think_off',
        'why': 'thinking genuinely disabled - what we believed we had been running',
        'prompt': BASE_PROMPT,
        'sampling': {**_SAMPLING_BASE, 'max_output_tokens': 4096,
                     'thinking_config': {'thinking_budget': 0, 'include_thoughts': False}},
    },
    {
        'name': 'D_k9_think_on',
        'why': 'B plus the k9 prompt: stopping rules read get_status instead of counting turns',
        'prompt': EXTRA_PROMPT_FILES.get('system_k9.md', BASE_PROMPT),
        'sampling': {**_SAMPLING_BASE, 'max_output_tokens': 16384,
                     'thinking_config': {'thinking_budget': 4096, 'include_thoughts': True}},
    },
]


# One arm per prompt variant in experiments/prompts/system_<name>.md: that prompt, the shipped
# sampling. Selected with --arms P_<name>.
for _fname, _text in EXTRA_PROMPT_FILES.items():
    if _fname.startswith('system_') and _fname.endswith('.md'):
        ARMS.append({'name': 'P_' + _fname[len('system_'):-3],
                     'why': f'experiments/prompts/{_fname} with the shipped sampling',
                     'prompt': _text, 'sampling': BASE_SAMPLING})

# Agent arms (--agent-arm NAME=PATH[:CALLS]): another agent.yaml in the same agent dir, with
# the shipped prompts and sampling, optionally with its own tool-call cap. k31 uses one to run
# k30's single agent next to the scout pipeline on the same tasks.
EXTRA_AGENT_ARMS = json.loads(r"""__AGENT_ARMS_JSON__""")
for _arm in EXTRA_AGENT_ARMS:
    ARMS.append({'name': _arm['name'],
                 'why': f"agent.yaml from {_arm['source']}"
                        + (f", {_arm['max_tool_calls']} tool calls" if _arm.get('max_tool_calls') else ''),
                 'prompt': BASE_PROMPT, 'sampling': BASE_SAMPLING,
                 'agent_yaml': _arm['agent_yaml'],
                 'max_tool_calls': _arm.get('max_tool_calls')})

_ARM_FILTER = json.loads(r"""__ARM_FILTER_JSON__""")
if _ARM_FILTER:
    ARMS = [a for a in ARMS if a['name'] in _ARM_FILTER]
    assert ARMS, f'--arms matched nothing; known names are in the builder'


def apply_arm(arm):
    """Write this arm's prompt and sampling config into the agent dir under test."""
    (AGENT_DIR / 'prompts' / 'system.md').write_text(arm['prompt'], encoding='utf-8')
    (AGENT_DIR / 'configs' / 'sampling.yaml').write_text(
        yaml.safe_dump(arm['sampling'], sort_keys=False), encoding='utf-8')
    # Always rewrite agent.yaml: an agent arm replaces it, every other arm gets the shipped one back.
    agent_text = arm.get('agent_yaml') or SUBMISSION_FILES['agent.yaml']
    if MODEL_NAME != DECLARED_MODEL:
        agent_text = re.sub(r'^(\s*model:\s*).*$', rf'\g<1>{MODEL_NAME}', agent_text, flags=re.MULTILINE)
    (AGENT_DIR / 'agent.yaml').write_text(agent_text, encoding='utf-8')


# Show what the harness will really run for each arm, before spending any GPU time on it.
from swegemma.config import build_submission_limits as _bsl
_, _gen = _bsl()
print(f'{len(ARMS)} arms x {len(SAMPLE_TASKS)} tasks')
print('')
for a in ARMS:
    r = _gen.validate_config(dict(a['sampling']), 'swe_coder')
    tc = r.get('thinking_config') or {}
    print(f"{a['name']:16} out={r['max_output_tokens']:<6} "
          f"thinking_budget={tc.get('thinking_budget')} "
          f"include_thoughts={tc.get('include_thoughts')} "
          f"prompt={len(a['prompt'])}ch")
    print(f"{'':16} {a['why']}")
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
SCORER_SANDBOX = __SCORER_SANDBOX__  # False = the plain subprocess sandbox of runs before k12
SESSION_DEADLINE_MIN = __DEADLINE_MIN__  # wall-clock minutes from the first cell; None = no guard
RESULTS_ROOT = WORKING_DIR / 'results'
RESULTS_ROOT.mkdir(parents=True, exist_ok=True)
BAR = '=' * 70

# --- vLLM watchdog (added after the k19 run: vLLM hung after task 10 and every later task
# made 0 calls; its log lives in a temp file that VllmServer.stop() deletes, so the cause
# was lost). Before every task: one real 1-token completion. If it fails, save the log,
# restart the server (at most MAX_RESTARTS times), and stop the run if it stays dead.
import shutil
import requests as _rq

MAX_RESTARTS = 2
RESTARTS = [0]


def save_vllm_log(name='vllm.log', tail_bytes=4_000_000):
    src = getattr(server_instance, 'log_path', None)
    if not src or not os.path.exists(src):
        return
    try:
        if getattr(server_instance, '_log_file_handle', None) is not None:
            server_instance._log_file_handle.flush()
        with open(src, 'rb') as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - tail_bytes))
            (WORKING_DIR / name).write_bytes(fh.read())
    except Exception as exc:
        print(f'   (could not save the vLLM log: {exc})', flush=True)


def server_alive(timeout=120):
    base = server_instance.base_url.rstrip('/')
    try:
        model_id = _rq.get(f'{base}/models', timeout=10).json()['data'][0]['id']
        r = _rq.post(f'{base}/completions', timeout=timeout,
                     json={'model': model_id, 'prompt': 'ok', 'max_tokens': 1})
        return r.status_code == 200
    except Exception as exc:
        print(f'   watchdog: {type(exc).__name__}: {str(exc)[:160]}', flush=True)
        return False


def free_gpus(wait=240):
    """VllmServer.stop() leaves a hung server's workers alive and holding the GPUs (the k20 smoke B
    restart failed with 'Free memory on device cuda:0 (1.59/22.03 GiB)'). Kill every process that
    holds a GPU except this notebook (it has a small CUDA context of its own) and anything named
    vLLM, then wait until the memory is really free."""
    import subprocess as _sp
    me = os.getpid()
    pids = _sp.run(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader'],
                   capture_output=True, text=True).stdout.split()
    for pid in {int(p) for p in pids if p.strip().isdigit()} - {me}:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    _sp.run(['pkill', '-9', '-i', '-f', 'vllm'], capture_output=True)
    used = []
    t0 = time.time()
    while time.time() - t0 < wait:
        out = _sp.run(['nvidia-smi', '--query-gpu=memory.used', '--format=csv,noheader,nounits'],
                      capture_output=True, text=True).stdout
        used = [int(x) for x in out.split() if x.strip().isdigit()]
        if used and max(used) < 2000:
            print(f'   GPUs free after {time.time() - t0:.0f}s: {used} MiB used', flush=True)
            return True
        time.sleep(5)
    print(f'   GPUs still busy after {wait}s: {used} MiB used', flush=True)
    return False


def ensure_server():
    """True if the model answers, after at most MAX_RESTARTS restarts in total."""
    if server_alive():
        return True
    while RESTARTS[0] < MAX_RESTARTS:
        RESTARTS[0] += 1
        save_vllm_log(f'vllm_crash_{RESTARTS[0]}.log')
        print(f'WATCHDOG: vLLM not answering - restart {RESTARTS[0]}/{MAX_RESTARTS}', flush=True)
        try:
            server_instance.stop()
        except Exception as exc:
            print(f'   stop raised {type(exc).__name__}: {exc}', flush=True)
        free_gpus()
        try:
            server_instance.start()
        except Exception as exc:
            print(f'   start raised {type(exc).__name__}: {exc}', flush=True)
            continue
        if server_alive():
            print('WATCHDOG: vLLM answering again', flush=True)
            return True
    return False


def run_arm(arm, tasks):
    """Evaluate every task under one arm.

    Rows are appended to disk as each task finishes, so a session that dies half
    way still leaves everything measured up to that point usable.
    """
    apply_arm(arm)
    out = RESULTS_ROOT / arm['name']
    (out / 'patches').mkdir(parents=True, exist_ok=True)
    (out / 'gold').mkdir(parents=True, exist_ok=True)
    (out / 'tools').mkdir(parents=True, exist_ok=True)

    cfg = EvalConfig(
        tasks_path=TASKS_PATH,
        snapshots_dir=DATA_DIR / 'snapshots',
        results_dir=out,
        submission_dir=AGENT_DIR,
        models=models,
        sandbox='subprocess',
        timeout_seconds=timeout_seconds,
        max_time_minutes=max_time_minutes,
        max_tool_calls=arm.get('max_tool_calls') or max_tool_calls,
        max_turns=max_turns,
        limits=limits,
        generation_constraints=gen_constraints,
        adapter_manifest=adapters,
        context_cache_config=ContextCacheConfig(
            min_tokens=2048, ttl_seconds=1800, cache_intervals=10),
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
    evaluator = Evaluator(cfg)
    if SCORER_SANDBOX:   # the gold check validated this sandbox at 127/129
        use_scorer_sandbox(evaluator, timeout_seconds)
    CURRENT_TASK['variant'] = arm['name']
    arm_rows = []

    for idx, task in enumerate(tasks, start=1):
        # A session killed by the quota loses its output, so stop starting tasks while
        # the worst case of the next one (the full per-task clock plus grading) still fits.
        elapsed_min = (time.time() - NOTEBOOK_T0) / 60
        if SESSION_DEADLINE_MIN and elapsed_min + max_time_minutes + 1.5 > SESSION_DEADLINE_MIN:
            print(f'DEADLINE: {elapsed_min:.1f} min used of {SESSION_DEADLINE_MIN}, '
                  f'skipping the remaining {len(tasks) - idx + 1} task(s)', flush=True)
            break
        if not ensure_server():
            print(f'WATCHDOG: vLLM dead after {MAX_RESTARTS} restarts, skipping the remaining '
                  f'{len(tasks) - idx + 1} task(s)', flush=True)
            save_vllm_log('vllm_final.log')
            break
        print(f"[{arm['name']}] [{idx}/{len(tasks)}] {task.instance_id} "
              f"({task.repo})...", flush=True)
        CURRENT_TASK['id'] = task.instance_id
        if SCORER_SANDBOX:
            SCORER_TASK['id'] = task.instance_id
        try:
            result = run_sync(
                evaluator.evaluate_task,
                task=task,
                task_index=idx,
                total_tasks=len(tasks),
            )
        except Exception as exc:  # one broken task must not cost us the whole arm
            print(f'   TASK RAISED {type(exc).__name__}: {exc}', flush=True)
            continue

        patch = (result.agent_patch or '').strip()
        (out / 'patches' / f'{task.instance_id}.patch').write_text(patch, encoding='utf-8')
        (out / 'gold' / f'{task.instance_id}.patch').write_text(
            task.patch or '', encoding='utf-8')

        row = {
            'arm': arm['name'],
            'instance_id': task.instance_id,
            'repo': task.repo,
            'resolved': bool(result.resolved),
            'patch_chars': len(patch),
            'tool_calls': result.tool_calls,
            'duration_s': round(result.duration_seconds, 1),
            'test_exit_code': result.test_exit_code,
            'error': (getattr(result, 'error', '') or '')[:300],
        }
        summary_row = tool_summary(task.instance_id, variant=arm['name'])
        row.update({k: summary_row[k]
                    for k in ('first_edit_at', 'edits', 'ran_pytest_at')})
        arm_rows.append(row)

        with (out / 'tools' / f'{task.instance_id}.json').open('w', encoding='utf-8') as fh:
            json.dump([e for e in TOOL_LOG
                       if e['task'] == task.instance_id
                       and e['variant'] == arm['name']], fh, indent=1)
        with (RESULTS_ROOT / 'task_results.jsonl').open('a', encoding='utf-8') as fh:
            fh.write(json.dumps(row))
            fh.write(chr(10))

        save_vllm_log()
        print('   ', summary_row['sequence'][:160], flush=True)
        print(f'  -> resolved={result.resolved} patch_chars={len(patch)} '
              f'tool_calls={result.tool_calls} {result.duration_seconds:.0f}s', flush=True)

    return arm_rows


rows = []
started = time.time()
for arm in ARMS:
    arm_started = time.time()
    print('')
    print(BAR, flush=True)
    print(f"{arm['name']}: {arm['why']}", flush=True)
    print(BAR, flush=True)
    rows.extend(run_arm(arm, SAMPLE_TASKS))
    mine = [r for r in rows if r['arm'] == arm['name']]
    done = sum(r['resolved'] for r in mine)
    print('')
    print(f"{arm['name']}: {done}/{len(mine)} resolved in "
          f"{(time.time() - arm_started) / 60:.1f} min", flush=True)
    # Checkpoint after each arm so a session cut short still yields a comparison.
    (WORKING_DIR / 'eval_rows_partial.json').write_text(
        json.dumps(rows, indent=1), encoding='utf-8')

print('')
print(f'wall clock: {(time.time() - started) / 60:.1f} min')
'''

CELL_SUMMARY = r'''
# The comparison. Every arm saw the same tasks, so read the paired columns, not just the rates.
import pandas as pd
import re

df = pd.DataFrame(rows)


def real_source_edit(arm_name, task_id):
    """True if the patch changed real source, not just a scratch file.

    The plain 'empty patch' count misled us once already: patches that contained
    only a repro script written into /workspace were never fixes.
    """
    f = RESULTS_ROOT / arm_name / 'patches' / f'{task_id}.patch'
    if not f.is_file():
        return False
    text = f.read_text(encoding='utf-8', errors='replace')
    if not text.strip():
        return False
    touched = [m.strip() for m in re.findall(r'^[+]{3} b/(.+)$', text, re.M)]
    touched = [t for t in touched if t != '/dev/null']
    return any(not re.search(r'repro|scratch|tmp_|debug|test_issue', t) for t in touched)


df['real_edit'] = [real_source_edit(r['arm'], r['instance_id'])
                   for _, r in df.iterrows()]

print('PER-ARM RESULT')
print('')
lines = []
for name, g in df.groupby('arm', sort=False):
    resolved = int(g['resolved'].sum())
    real = int(g['real_edit'].sum())
    conv = (resolved / real) if real else 0.0
    timeouts = int(g['error'].astype(str).str.contains('session timeout', case=False).sum())
    lines.append({
        'arm': name,
        'tasks': len(g),
        'resolved': resolved,
        'rate': round(resolved / len(g), 3) if len(g) else 0.0,
        'real_source_edits': real,
        'conversion': round(conv, 2),
        'timeouts': timeouts,
        'median_calls': int(g['tool_calls'].median()),
        'median_secs': round(float(g['duration_s'].median()), 0),
    })
per_arm = pd.DataFrame(lines)
display(per_arm)

n_tasks = df['instance_id'].nunique()
print('')
print(f'one task is worth {1 / n_tasks:.3f} on {n_tasks} tasks - a one-task gap is noise.')
print('What makes this run readable is the pairing: look at which tasks flipped.')

# Paired view: one row per task, one column per arm.
print('')
print('PAIRED BY TASK (resolved)')
pivot = df.pivot_table(index='instance_id', columns='arm', values='resolved',
                       aggfunc='first')
display(pivot)

arms_seen = list(df['arm'].drop_duplicates())
if len(arms_seen) >= 2:
    base = arms_seen[0]
    print('')
    print(f'FLIPS AGAINST {base}')
    for other in arms_seen[1:]:
        if base not in pivot.columns or other not in pivot.columns:
            continue
        won = pivot.index[(pivot[other] == True) & (pivot[base] == False)].tolist()
        lost = pivot.index[(pivot[other] == False) & (pivot[base] == True)].tolist()
        print(f'  {other}: +{len(won)} -{len(lost)}   gained={won} lost={lost}')

summary = {
    'model': MODEL_NAME,
    'gpu_count': GPU_COUNT,
    'tasks': n_tasks,
    'budgets': {
        'max_time_minutes': max_time_minutes,
        'max_tool_calls': max_tool_calls,
        'max_turns': max_turns,
        'timeout_seconds': timeout_seconds,
    },
    'arms': [
        {'name': a['name'], 'why': a['why'], 'sampling': a['sampling'],
         'prompt_chars': len(a['prompt'])}
        for a in ARMS
    ],
    'per_arm': lines,
    'rows': rows,
}
(WORKING_DIR / 'eval_summary.json').write_text(json.dumps(summary, indent=2),
                                               encoding='utf-8')
df.to_csv(WORKING_DIR / 'eval_results.csv', index=False)
print('')
print('wrote eval_summary.json and eval_results.csv; per-arm patches, logs, traces and '
      f'tool logs are under {RESULTS_ROOT}/<arm>/')
display(df)
'''



def build_notebook(
    files: dict[str, str],
    subset: list[str],
    extra_prompts: dict[str, str],
    arms: list[str] | None = None,
    deadline_min: float | None = None,
    scorer: bool = True,
    model: str | None = None,
    local: dict | None = None,
    agent_arms: list[dict] | None = None,
) -> dict:
    """local: None for Kaggle, else {'working_dir', 'gpu_util', 'vllm_args'} for a WSL run."""
    submission_cell = (
        CELL_SUBMISSION_TEMPLATE.replace("__SUBMISSION_JSON__", json.dumps(files, indent=1))
        .replace("__WORKING_DIR__", repr(local["working_dir"] if local else "/kaggle/working"))
        .replace("__FORCE_MODEL__", repr(model))
    )
    server_cell = (
        CELL_SERVER.replace("__LOCAL_VLLM_ARGS__", repr(list(local["vllm_args"]) if local else []))
        .replace("__GPU_UTIL__", repr(local["gpu_util"] if local else 0.90))
    )
    setup_cell = CELL_SETUP
    if local:
        # The WSL venv already holds every package (scripts/local_lab_setup.py --install).
        setup_cell = CELL_SETUP.split("WHEELHOUSE_DIR = ")[0] + (
            "print('local run: packages come from the venv, no wheelhouse install')\n")
    tasks_cell = CELL_TASKS_TEMPLATE.replace("__SUBSET_JSON__", json.dumps(subset, indent=4))
    arms_cell = CELL_ARMS_TEMPLATE.replace(
        "__EXTRA_PROMPTS_JSON__", json.dumps(extra_prompts, indent=1)
    ).replace("__ARM_FILTER_JSON__", json.dumps(arms or [])
    ).replace("__AGENT_ARMS_JSON__", json.dumps(agent_arms or [], indent=1))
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
        code(setup_cell),
        md("## 2b. Tool instrumentation"),
        code(CELL_INSTRUMENT),
        *([md("## 2c. Scorer-like task sandbox"), code(scorer_sandbox.CELL)] if scorer else []),
        md("## 3. The submission under test"),
        code(submission_cell),
        md("## 4. Fixed task subset"),
        code(tasks_cell),
        md(
            "## 4b. The arms under test\n"
            "\n"
            "Every arm runs the same tasks in the same session, so the comparison is paired\n"
            "and the vLLM startup is paid once. This cell prints what the harness will\n"
            "really run for each arm before any GPU time is spent.\n"
        ),
        code(arms_cell),
        md("## 5. Start vLLM"),
        code(server_cell),
        md("## 6. Evaluate"),
        code(CELL_EVAL.replace("__DEADLINE_MIN__", repr(deadline_min))
             .replace("__SCORER_SANDBOX__", repr(scorer))),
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
        "dataset_sources": ["metric/gemma-4-developer-agent-wheelhouse", *scorer_sandbox.DATASETS],
        "kernel_sources": [],
        "competition_sources": ["gemma-4-developer-agent"],
        "model_sources": [
            "google/gemma-4/Other/gemma-4-31b-it-qat-w4a16-ct/2",
            "google/gemma-4/Other/gemma-4-12b-it-qat-w4a16-ct/2",
            "google/gemma-4/Other/gemma-4-e4b-it-qat-w4a16-ct/2",
            "google/gemma-4/Other/gemma-4-e2b-it-qat-w4a16-ct/2",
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
        "--subset",
        type=Path,
        metavar="FILE",
        help=(
            "task subset to evaluate (default kaggle/eval_subset.json). Use "
            "kaggle/eval_subset_45.json for a confirmation run: it contains the 20 and "
            "halves the noise band, at roughly double the quota per arm"
        ),
    )
    parser.add_argument(
        "--arms",
        metavar="NAMES",
        help=(
            "comma-separated arm names to keep, e.g. 'A_current,B_think_on'. Default: all "
            "four. Each arm costs about 1.5 h of GPU quota on the 20-task subset"
        ),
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
    parser.add_argument(
        "--deadline-min",
        type=float,
        metavar="MIN",
        help=(
            "stop starting tasks once the next one could end past MIN wall-clock minutes "
            "into the session. A 4x L4 session burns GPU quota at about twice the wall "
            "clock, and a session the quota kills loses its output"
        ),
    )
    parser.add_argument(
        "--plain-sandbox",
        action="store_true",
        help=(
            "use the harness's plain subprocess sandbox, as every run before k12 did. It fails "
            "the gold patch on 77 of 129 tasks (fastapi 57 of 67), so only for comparisons"
        ),
    )
    parser.add_argument(
        "--agent-arm",
        action="append",
        default=[],
        metavar="NAME=PATH[:CALLS]",
        help=(
            "add an arm that runs another agent.yaml (PATH, relative to the repo root) with the "
            "shipped prompts and sampling, optionally with its own tool-call cap CALLS. "
            "Repeatable; select it with --arms as_built,NAME"
        ),
    )
    add_model_and_local_args(parser)
    args = parser.parse_args()
    model = model_name(args.model)
    local, run_name = local_config(args, "eval")

    KAGGLE_DIR.mkdir(exist_ok=True)
    subset_file = args.subset or SUBSET_FILE
    # --subset is usually typed relative to the repo root, not to the shell's cwd.
    if not subset_file.is_absolute():
        subset_file = ROOT / subset_file
    if args.subset and not subset_file.is_file():
        raise SystemExit(f"no such subset file: {subset_file}")
    if args.resubset or not subset_file.is_file():
        subset = pick_subset(SUBSET_SHARE)
        subset_file.write_text(json.dumps(subset, indent=2) + "\n", encoding="utf-8")
        print(f"picked {len(subset)} tasks -> {subset_file.relative_to(ROOT)}")
    else:
        subset = json.loads(subset_file.read_text(encoding="utf-8"))
        print(f"subset: {subset_file.relative_to(ROOT)} ({len(subset)} tasks)")

    if args.smoke:
        preferred = [t for t in SMOKE_PREFERRED if t in subset]
        rest = [t for t in subset if t not in preferred]
        subset = (preferred + rest)[: args.smoke]
        print(f"SMOKE TEST: {subset} - not a measurement")

    files = read_submission()
    extra_prompts = read_extra_prompts()
    arms = [a.strip() for a in args.arms.split(",") if a.strip()] if args.arms else None
    if local and not arms:
        arms = ["as_built"]   # the A-D arms are the k9 experiment; locally run what we ship
    agent_arms = []
    for spec in args.agent_arm:
        name, _, rest = spec.partition("=")
        path, _, calls = rest.partition(":")
        if not name or not path:
            raise SystemExit(f"--agent-arm wants NAME=PATH[:CALLS], got {spec!r}")
        agent_path = ROOT / path
        if not agent_path.is_file():
            raise SystemExit(f"--agent-arm: no such file {path}")
        agent_arms.append({"name": name, "source": path,
                           "agent_yaml": agent_path.read_text(encoding="utf-8"),
                           "max_tool_calls": int(calls) if calls else None})
    notebook = build_notebook(files, subset, extra_prompts, arms, args.deadline_min,
                              scorer=not args.plain_sandbox, model=model, local=local,
                              agent_arms=agent_arms)
    if local:
        LOCAL_DIR.mkdir(exist_ok=True)
        out = LOCAL_DIR / f"{run_name}.ipynb"
        out.write_text(json.dumps(notebook, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {out.relative_to(ROOT)} ({len(files)} submission files, {len(subset)} "
              f"tasks, model {model or 'as declared'}, arms {arms})")
        print(f"results will go to runs/{run_name}/ - open the notebook in VS Code (WSL window)")
        print("fetch the task snapshots first (in WSL, once per task):")
        print(f"  python scripts/local_lab_setup.py --tasks {' '.join(subset)}")
        return 0
    (KAGGLE_DIR / NOTEBOOK_NAME).write_text(
        json.dumps(notebook, indent=1) + "\n", encoding="utf-8"
    )
    (KAGGLE_DIR / "kernel-metadata.json").write_text(
        json.dumps(kernel_metadata(), indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"wrote kaggle/{NOTEBOOK_NAME} ({len(files)} submission files, "
        f"{len(subset)} tasks, {len(extra_prompts)} extra prompt variant(s))"
    )
    print("push it with:  .venv/Scripts/kaggle.exe kernels push -p kaggle")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
