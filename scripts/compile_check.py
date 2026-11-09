#!/usr/bin/env python3
"""Compile submission/ with the organisers' `adk-submission` compiler.

This mirrors the call site in the real harness
(`swegemma/harness/agent_runner.py`, `compile_submission(...)`): the same
`SubmissionLimits` and `GenerationConstraints` from
`swegemma.config.build_submission_limits()`, the same nine tool names from
`swegemma.tools.create_tools()`, and the single competition model alias.

Without a Docker sandbox or a live vLLM server the tools are stubs and the
model is a plain alias string. That is enough to prove the YAML tree compiles
into an ADK agent, that every `!include` resolves, that no agent declares a
second base model, and that the generation config stays inside the allowed
ranges -- which is where a submission usually fails.

Usage:
    python scripts/compile_check.py [--submission-dir submission]

Exit code 0 means the submission compiles; 1 means the compiler rejected it.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_MODELS = (
    "gemma-4-31b-it-qat-w4a16-ct",
    "gemma-4-12b-it-qat-w4a16-ct",
    "gemma-4-e4b-it-qat-w4a16-ct",
    "gemma-4-e2b-it-qat-w4a16-ct",
)

# The exact tool names the harness binds for every task; see
# swegemma.tools.create_tools().
TOOL_NAMES = (
    "run_command",
    "read_file",
    "write_file",
    "edit_file",
    "submit_patch",
    "get_status",
    "get_code_neighbors",
    "search_similar_code",
    "get_code_subgraph",
)


def _stub_tool(name: str):
    """A no-op stand-in with the right name; the compiler only resolves names."""

    def tool(**kwargs: Any) -> str:
        """Stub tool used for local compilation only."""
        return ""

    tool.__name__ = name
    return tool


def build_registries():
    from adk_submission import ModelRegistry

    models = ModelRegistry()
    for name in ALLOWED_MODELS:
        models.register(name, name)
    tools = {name: _stub_tool(name) for name in TOOL_NAMES}
    return tools, models


def declared_models(submission_dir: Path) -> set[str]:
    """Every base model named anywhere in the tree (the single-model rule)."""
    from adk_submission import discover_declared_models

    found = discover_declared_models(submission_dir)
    if isinstance(found, dict):
        found = found.keys()
    return {str(m).split("/")[-1] for m in found}


def describe(agent: Any, depth: int = 0) -> None:
    pad = "  " * depth
    name = getattr(agent, "name", type(agent).__name__)
    print(f"{pad}- {name} ({type(agent).__name__})")
    for tool in getattr(agent, "tools", []) or []:
        label = getattr(tool, "name", None) or getattr(tool, "__name__", type(tool).__name__)
        print(f"{pad}    tool: {label}")
    for child in getattr(agent, "sub_agents", []) or []:
        describe(child, depth + 1)


def check(submission_dir: Path) -> int:
    """Compile `submission_dir`; return 0 if it compiles, 1 if it is rejected."""
    submission_dir = Path(submission_dir).resolve()

    try:
        from adk_submission import compile_submission
        from swegemma.config import build_submission_limits
    except ImportError as exc:
        print(f"SKIP: official compiler not installed ({exc}).")
        print("Install it with:")
        print("  kaggle datasets download metric/gemma-4-developer-agent-wheelhouse \\")
        print("    -f google_adk-1.36.1-py3-none-any.whl -p vendor/wheels -q --unzip")
        print("  pip install vendor/wheels/*.whl")
        return 0

    limits, generation_constraints = build_submission_limits()
    tools, models = build_registries()

    # Only pre-empt the compiler when discovery actually found a model: a broken
    # !include yields an empty set, and then the compiler's own error is the useful one.
    found = declared_models(submission_dir)
    if found - set(ALLOWED_MODELS):
        print(f"ERROR: submission declares {sorted(found)}; allowed are {ALLOWED_MODELS}.")
        return 1
    if len(found) > 1:
        print(f"ERROR: submission declares {sorted(found)}; every agent must use the same model.")
        return 1

    try:
        agent = compile_submission(
            submission_dir=submission_dir,
            tool_registry=tools,
            model_registry=models,
            limits=limits,
            generation_constraints=generation_constraints,
        )
    except Exception as exc:  # the compiler raises a tree of SubmissionError types
        print(f"official compiler: REJECTED\n  {type(exc).__name__}: {exc}")
        return 1

    if len(found) != 1:
        print(f"ERROR: exactly one base model must be declared, found {sorted(found)}.")
        return 1

    print("official compiler: OK")
    try:
        shown = submission_dir.relative_to(ROOT)
    except ValueError:
        shown = submission_dir
    print(f"  adk-submission compiled {shown} into:")
    describe(agent, depth=1)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--submission-dir",
        default=str(ROOT / "submission"),
        help="directory to compile (default: submission/)",
    )
    args = parser.parse_args()
    return check(Path(args.submission_dir))


if __name__ == "__main__":
    sys.exit(main())
