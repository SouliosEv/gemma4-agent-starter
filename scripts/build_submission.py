#!/usr/bin/env python3
"""Validate submission/ against the competition rules and build dist/submission.zip.

Usage:
    python scripts/build_submission.py            # validate + build
    python scripts/build_submission.py --check    # validate only

Rules checked (from the competition's harness notes, collected 2026-10-01 -- re-check the
Kaggle data tab's HARNESS_README.md, the organizers change things):
  * agent.yaml exists at the root
  * only allowed file types, no symlinks, no '..' paths
  * every agent uses the one allowed model
  * max_output_tokens <= 32768
  * LoRA adapters: at most 8, rank <= 128, both required files present
  * unpacked size < 3 GiB
  * every !include target exists
  * worst-case runtime fits the 12 hour limit
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUBMISSION = ROOT / "submission"
DIST = ROOT / "dist"

# The four base models the competition accepts (Overview page, 2026-10-31). One per submission;
# E2B and E4B are the ones eligible for the Small Model Prize.
ALLOWED_MODELS = (
    "gemma-4-31b-it-qat-w4a16-ct",
    "gemma-4-12b-it-qat-w4a16-ct",
    "gemma-4-e4b-it-qat-w4a16-ct",
    "gemma-4-e2b-it-qat-w4a16-ct",
)
ALLOWED_SUFFIXES = {".yaml", ".yml", ".md", ".txt", ".py", ".json", ".safetensors"}
MAX_UNPACKED_BYTES = 3 * 1024**3
MAX_OUTPUT_TOKENS = 32768
MAX_ADAPTERS = 8
MAX_LORA_RANK = 128
RUN_LIMIT_MINUTES = 12 * 60
ASSUMED_TASKS = 120
ASSUMED_SETUP_MINUTES = 1.0
DEFAULT_TASK_MINUTES = 60.0

INCLUDE_RE = re.compile(r"!include\s+(\S+)")
MODEL_RE = re.compile(r"^\s*model:\s*([^\s#]+)", re.MULTILINE)
MAX_TOKENS_RE = re.compile(r"^\s*max_output_tokens:\s*(\d+)", re.MULTILINE)
TASK_MINUTES_RE = re.compile(r"^\s*max_time_minutes:\s*([0-9.]+)", re.MULTILINE)


def collect_files() -> list[Path]:
    return sorted(p for p in SUBMISSION.rglob("*") if p.is_file() or p.is_symlink())


def validate() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if not SUBMISSION.is_dir():
        return [f"missing folder: {SUBMISSION}"], warnings
    if not (SUBMISSION / "agent.yaml").is_file():
        errors.append("agent.yaml must exist at the root of submission/")

    files = collect_files()
    total_bytes = 0
    for path in files:
        rel = path.relative_to(SUBMISSION).as_posix()
        if path.is_symlink():
            errors.append(f"{rel}: symlinks are not allowed")
            continue
        if ".." in Path(rel).parts:
            errors.append(f"{rel}: '..' in path is not allowed")
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            errors.append(f"{rel}: file type '{path.suffix}' is not allowed")
        total_bytes += path.stat().st_size

    if total_bytes >= MAX_UNPACKED_BYTES:
        errors.append(f"unpacked size {total_bytes / 1024**3:.2f} GiB, limit is 3 GiB")

    yaml_files = [p for p in files if p.suffix.lower() in {".yaml", ".yml"} and not p.is_symlink()]
    declared: set[str] = set()
    for path in yaml_files:
        rel = path.relative_to(SUBMISSION).as_posix()
        text = path.read_text(encoding="utf-8")

        for target in INCLUDE_RE.findall(text):
            if ".." in Path(target).parts or Path(target).is_absolute():
                errors.append(f"{rel}: !include '{target}' must stay inside submission/")
            elif not (SUBMISSION / target).is_file():
                errors.append(f"{rel}: !include target '{target}' does not exist")

        for model in MODEL_RE.findall(text):
            model = model.strip("\"'")
            if model not in ALLOWED_MODELS:
                errors.append(f"{rel}: model '{model}' is not allowed, use one of {ALLOWED_MODELS}")
            declared.add(model)

        for tokens in MAX_TOKENS_RE.findall(text):
            if int(tokens) > MAX_OUTPUT_TOKENS:
                errors.append(f"{rel}: max_output_tokens {tokens} exceeds {MAX_OUTPUT_TOKENS}")

    if len(declared) > 1:
        errors.append(f"every agent must use the same model, found {sorted(declared)}")

    agent_yaml = SUBMISSION / "agent.yaml"
    if agent_yaml.is_file() and not MODEL_RE.search(agent_yaml.read_text(encoding="utf-8")):
        errors.append("agent.yaml: no 'model:' key found")

    adapters_dir = SUBMISSION / "adapters"
    if adapters_dir.is_dir():
        adapters = sorted(p for p in adapters_dir.iterdir() if p.is_dir())
        if len(adapters) > MAX_ADAPTERS:
            errors.append(f"{len(adapters)} adapters found, limit is {MAX_ADAPTERS}")
        for adapter in adapters:
            config = adapter / "adapter_config.json"
            weights = adapter / "adapter_model.safetensors"
            if not config.is_file():
                errors.append(f"adapters/{adapter.name}: adapter_config.json is missing")
            else:
                try:
                    rank = json.loads(config.read_text(encoding="utf-8")).get("r")
                except json.JSONDecodeError as exc:
                    errors.append(f"adapters/{adapter.name}: adapter_config.json is invalid ({exc})")
                else:
                    if not isinstance(rank, int):
                        errors.append(f"adapters/{adapter.name}: no integer rank 'r' in config")
                    elif rank > MAX_LORA_RANK:
                        errors.append(f"adapters/{adapter.name}: rank {rank} exceeds {MAX_LORA_RANK}")
            if not weights.is_file():
                errors.append(f"adapters/{adapter.name}: adapter_model.safetensors is missing")

    eval_config = SUBMISSION / "eval_config.yaml"
    task_minutes = DEFAULT_TASK_MINUTES
    if eval_config.is_file():
        match = TASK_MINUTES_RE.search(eval_config.read_text(encoding="utf-8"))
        if match:
            task_minutes = float(match.group(1))
    else:
        warnings.append("no eval_config.yaml: the default is 60 min per task, which cannot finish")
    worst_case = ASSUMED_TASKS * (task_minutes + ASSUMED_SETUP_MINUTES)
    if worst_case > RUN_LIMIT_MINUTES:
        warnings.append(
            f"worst case {worst_case / 60:.1f} h for {ASSUMED_TASKS} tasks exceeds the 12 h limit; "
            "exceeding it fails the whole submission"
        )

    return errors, warnings


def build() -> tuple[Path, list[str]]:
    """Write dist/submission.zip and verify it, returning its member names."""
    DIST.mkdir(exist_ok=True)
    target = DIST / "submission.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in collect_files():
            archive.write(path, path.relative_to(SUBMISSION).as_posix())

    # Read the finished file back once. On Windows a virus scanner can still hold
    # the handle for a moment, which surfaces as a truncated central directory,
    # so retry briefly instead of failing a build that is actually fine.
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            with zipfile.ZipFile(target) as archive:
                names = archive.namelist()
                if archive.testzip() is not None:
                    raise RuntimeError(f"corrupt member in {target.name}")
                if "agent.yaml" not in names:
                    raise RuntimeError("agent.yaml is not at the root of the zip")
                return target, names
        except zipfile.BadZipFile as exc:
            last_error = exc
            time.sleep(0.2 * (attempt + 1))
    raise RuntimeError(f"{target} could not be read back after writing: {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="validate only, do not build the zip")
    parser.add_argument(
        "--skip-compile",
        action="store_true",
        help="skip the official adk-submission compiler step",
    )
    args = parser.parse_args()

    errors, warnings = validate()
    for warning in warnings:
        print(f"WARNING: {warning}")
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        print(f"\n{len(errors)} problem(s); nothing was built.")
        return 1

    print("validation: OK")

    if not args.skip_compile:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compile_check

        if compile_check.check(SUBMISSION) != 0:
            print()
            print("the official compiler rejected the submission; nothing was built.")
            return 1

    if args.check:
        return 0
    target, names = build()
    for name in names:
        print(f"  {name}")
    print(f"built {target.relative_to(ROOT)} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
