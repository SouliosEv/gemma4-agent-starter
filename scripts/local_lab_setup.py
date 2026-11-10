#!/usr/bin/env python3
"""Prepare the WSL lab: Kaggle's /kaggle/input layout, the harness packages, the model link.

Run INSIDE WSL with the lab venv (the repo is reached through /mnt/c):

    cd /mnt/c/Development/gemma4-agent-starter
    ~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py --install          # once
    ~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py                    # data + model link
    ~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py --tasks fastapi_15588
    ~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py --subset kaggle/eval_subset.json

Why the Kaggle layout: the eval and lab notebooks (scripts/build_notebook.py) and the scorer-like
sandbox (scripts/scorer_sandbox.py) read /kaggle/input/... and write /kaggle/working. Recreating
those paths lets the SAME cells run on the laptop; only `--local` in the builder changes the
working dir, the vLLM memory share and the wheelhouse install.

What it downloads (about 0,55 GB plus 0,1-0,4 GB per task):
  competition  everything except embeddings/, graphs/ (the graph tools are not registered) and
               snapshots/ (21,5 GB; only the tasks you name, one .tgz each)
  datasets     zbigniewkirchner/gemma-4-agent-local-eval-pythons and -wheels (scorer sandbox)
Everything is skipped when already present, so re-running is cheap.

/kaggle must exist and belong to you first (the script prints the one sudo command if not).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPETITION = "gemma-4-developer-agent"
KAGGLE = Path("/kaggle")
INPUT = KAGGLE / "input"
COMP_DIR = INPUT / "competitions" / COMPETITION
DATASETS = [
    "zbigniewkirchner/gemma-4-agent-local-eval-pythons",
    "zbigniewkirchner/gemma-4-agent-local-eval-wheels",
]
SKIP_PREFIXES = ("embeddings/", "graphs/", "snapshots/")
MODELS = {
    "31b": "gemma-4-31b-it-qat-w4a16-ct",
    "12b": "gemma-4-12b-it-qat-w4a16-ct",
    "e4b": "gemma-4-e4b-it-qat-w4a16-ct",
    "e2b": "gemma-4-e2b-it-qat-w4a16-ct",
}

# Versions of the Kaggle wheelhouse (metric/gemma-4-developer-agent-wheelhouse) where they exist,
# so the harness talks to the same libraries as on Kaggle. litellm is not in the wheelhouse (the
# Kaggle image brings it); its pin below is the newest version that works with mcp<2. vllm 0.19.1 and torch are already in the venv.
PIP_PACKAGES = [
    "google-adk==1.36.1",
    "google-genai==2.11.0",
    "transformers==5.13.1",
    "tokenizers==0.22.2",
    # litellm 1.106+ imports mcp.types.CacheableResult (mcp 2.x); google-adk 1.36.1 pins mcp<2, and
    # with litellm 1.108.3 every model call failed (2026-11-09). 1.105.7 verified against vLLM.
    "litellm==1.105.7",
    "docker>=7.0.0",
    "networkx>=3.0",
    "pandas>=2.0.0",
    "cachetools>=5.0.0",
    "python-dotenv>=1.0.0",
    "accelerate",
    "kaggle",
    "ipykernel",
    "nbconvert",
    "jupyterlab",
]
# Installed AFTER the list above, on purpose against google-adk's declared starlette<1.
# vllm 0.19.1 comes with fastapi 0.141 (whose _IncludedRouter routes have no .path) and needs
# prometheus-fastapi-instrumentator 8.x, which needs starlette>=1. With adk's starlette 0.52 and
# instrumentator 7.1 (tried 2026-11-09) every vLLM request failed with
# "'_IncludedRouter' object has no attribute 'path'". google-adk uses starlette only for its own
# web UI (`adk web`), which the harness never starts; the harness imports fine with starlette 1.x.
VLLM_WEB_STACK = ["starlette>=1,<2", "prometheus-fastapi-instrumentator>=8,<9"]
# Our copies of the organisers' wheels (vendor/wheels, from the same wheelhouse), installed
# without dependencies so they cannot move torch or vllm.
OWN_WHEELS = ["adk_eval_core-*.whl", "adk_submission-*.whl", "swegemma-*.whl"]


def say(msg: str) -> None:
    print(msg, flush=True)


def check_root() -> None:
    if sys.platform != "linux":
        sys.exit("Run this inside WSL (Ubuntu), with ~/gemma-lab/.venv/bin/python.")
    if not KAGGLE.is_dir() or not os.access(KAGGLE, os.W_OK):
        sys.exit("/kaggle is missing or not yours. Create it once with:\n"
                 "  sudo mkdir -p /kaggle && sudo chown \"$USER:\" /kaggle\n"
                 "then run this script again.")
    for d in (COMP_DIR, KAGGLE / "working"):
        d.mkdir(parents=True, exist_ok=True)


def install() -> None:
    say("== pip: harness dependencies (Kaggle wheelhouse versions)")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *PIP_PACKAGES], check=True)
    say("== pip: vLLM's web stack back (pip will report google-adk's starlette<1 as a conflict)")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *VLLM_WEB_STACK], check=True)
    wheels = [str(w) for pat in OWN_WHEELS for w in sorted((ROOT / "vendor" / "wheels").glob(pat))]
    if len(wheels) != len(OWN_WHEELS):
        sys.exit(f"expected {len(OWN_WHEELS)} wheels in vendor/wheels, found {wheels}. "
                 "Run scripts/fetch_wheels.py on Windows first.")
    say("== pip: our harness wheels, --no-deps")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-deps",
                    "--force-reinstall", *wheels], check=True)
    say("== pip check (expected: google-adk starlette<1 and opentelemetry; anything about "
        "vllm, torch or transformers is worth a look)")
    subprocess.run([sys.executable, "-m", "pip", "check"])
    say("== registering the Jupyter kernel 'gemma-lab'")
    subprocess.run([sys.executable, "-m", "ipykernel", "install", "--user", "--name",
                    "gemma-lab", "--display-name", "gemma-lab (vllm 0.19.1)"], check=True)


def api():
    from kaggle.api.kaggle_api_extended import KaggleApi

    a = KaggleApi()
    a.authenticate()
    return a


def list_competition(a) -> dict[str, int]:
    files, token = {}, None
    while True:
        r = a.competition_list_files(COMPETITION, page_token=token, page_size=200)
        files.update({f.name: int(f.total_bytes or 0) for f in r.files})
        token = r.next_page_token
        if not token:
            return files


def fetch_competition_file(a, name: str, size: int) -> bool:
    """Download one competition file to its Kaggle path. True if it was downloaded."""
    target = COMP_DIR / name
    if target.is_file() and (not size or target.stat().st_size == size):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        a.competition_download_file(COMPETITION, name, path=str(COMP_DIR), quiet=True, unzip=True)
    except TypeError:   # older kaggle clients have no unzip=; large files then arrive as .zip
        a.competition_download_file(COMPETITION, name, path=str(COMP_DIR), quiet=True)
        wrapped = target.with_name(target.name + ".zip")
        if wrapped.is_file():
            import zipfile

            with zipfile.ZipFile(wrapped) as z:
                z.extractall(target.parent)
            wrapped.unlink()
    if not target.is_file():
        sys.exit(f"download of {name} did not produce {target}")
    return True


def fetch_base(a, files: dict[str, int]) -> None:
    small = {n: s for n, s in files.items() if not n.startswith(SKIP_PREFIXES)}
    say(f"== competition: {len(small)} files ({sum(small.values()) / 1e6:.0f} MB) -> {COMP_DIR}")
    got = sum(fetch_competition_file(a, n, s) for n, s in sorted(small.items()))
    say(f"   {got} downloaded, {len(small) - got} already there")
    for ref in DATASETS:
        dest = INPUT / "datasets" / ref
        done = dest / ".complete"
        if done.is_file():
            say(f"== dataset {ref}: already there")
            continue
        say(f"== dataset {ref} -> {dest}")
        dest.mkdir(parents=True, exist_ok=True)
        a.dataset_download_files(ref, path=str(dest), unzip=True, quiet=False)
        done.write_text("ok\n")


def task_ids(args) -> list[str]:
    ids = list(args.tasks or [])
    for sub in args.subset or []:
        path = Path(sub)
        if not path.is_absolute():
            path = ROOT / path
        ids += json.loads(path.read_text(encoding="utf-8"))
    return list(dict.fromkeys(ids))


def fetch_tasks(a, files: dict[str, int], ids: list[str]) -> None:
    missing = [i for i in ids if f"snapshots/{i}.tgz" not in files]
    if missing:
        sys.exit(f"no snapshot on Kaggle for: {missing}")
    need = {i: files[f"snapshots/{i}.tgz"] for i in ids}
    say(f"== snapshots: {len(ids)} task(s), {sum(need.values()) / 1e6:.0f} MB in total")
    for i, size in need.items():
        if fetch_competition_file(a, f"snapshots/{i}.tgz", size):
            say(f"   {i}: {size / 1e6:.0f} MB downloaded")
        else:
            say(f"   {i}: already there")


def link_model(model_dir: Path, model: str) -> None:
    """Point Kaggle's model mount path at the local weights (the notebook's MODEL_PATH)."""
    model_dir = model_dir.expanduser()
    configs = sorted(model_dir.rglob("config.json"), key=lambda p: len(p.parts))
    if not configs:
        say(f"== model: no config.json under {model_dir} yet (still downloading?) - skipped")
        return
    weights = configs[0].parent
    link = INPUT / "models" / "google" / "gemma-4" / "other" / model / "2"
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.exists():
        if link.resolve() == weights.resolve():
            say(f"== model: {link} -> {weights} (already linked)")
            return
        link.unlink()
    link.symlink_to(weights, target_is_directory=True)
    say(f"== model: {link} -> {weights}")


def status() -> None:
    say("== status")
    snaps = sorted(p.stem for p in (COMP_DIR / "snapshots").glob("*.tgz"))
    say(f"   tasks.jsonl: {(COMP_DIR / 'tasks.jsonl').is_file()}   snapshots: {len(snaps)} "
        f"{snaps[:8]}{' ...' if len(snaps) > 8 else ''}")
    for ref in DATASETS:
        say(f"   {ref.split('/')[1]}: {(INPUT / 'datasets' / ref / '.complete').is_file()}")
    models = INPUT / "models" / "google" / "gemma-4" / "other"
    for m in sorted(models.glob("*/2")) if models.is_dir() else []:
        say(f"   model {m.parent.name}: {m.resolve()}")
    for mod in ("vllm", "swegemma", "adk_submission", "google.adk", "litellm"):
        try:
            __import__(mod)
            say(f"   import {mod}: ok")
        except Exception as exc:  # noqa: BLE001 - this is a report, not control flow
            say(f"   import {mod}: FAILED ({type(exc).__name__}: {str(exc)[:100]})")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--install", action="store_true",
                   help="pip-install the harness packages into this venv (once)")
    p.add_argument("--tasks", nargs="+", metavar="ID", help="task snapshots to download")
    p.add_argument("--subset", nargs="+", metavar="FILE",
                   help="subset JSON files (e.g. kaggle/eval_subset.json) whose snapshots to fetch")
    p.add_argument("--model", default="e4b", help="model to link: 31b, 12b, e4b, e2b (default e4b)")
    p.add_argument("--model-dir", type=Path, default=Path("~/models/e4b"),
                   help="local weights folder (default ~/models/e4b)")
    p.add_argument("--no-data", action="store_true", help="skip the competition/dataset download")
    args = p.parse_args()

    check_root()
    if args.install:
        install()
    model = MODELS.get(args.model.lower(), args.model)
    link_model(args.model_dir, model)
    if not args.no_data or args.tasks or args.subset:
        a = api()
        files = list_competition(a)
        if not args.no_data:
            fetch_base(a, files)
        ids = task_ids(args)
        if ids:
            fetch_tasks(a, files, ids)
    status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
