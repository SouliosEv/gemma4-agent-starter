#!/usr/bin/env python3
"""Download the current ADK/swegemma wheels from the Kaggle wheelhouse dataset.

The organisers republish `metric/gemma-4-developer-agent-wheelhouse` with new
versions (adk_submission went 0.2.12 -> 0.2.13 before we started), so pinning
exact filenames in the README rots. This resolves whatever is currently
published and downloads it into vendor/wheels/.

Usage:
    python scripts/fetch_wheels.py            # download only
    python scripts/fetch_wheels.py --install  # download, then pip install into .venv

Needs a Kaggle token (~/.kaggle/access_token) and accepted competition rules.
"""
from __future__ import annotations

import argparse
import csv
import io
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor" / "wheels"
DATASET = "metric/gemma-4-developer-agent-wheelhouse"

# swegemma pulls in torch/transformers, which we never need locally: compiling a
# submission does not serve a model. So it is installed without dependencies and
# the handful of light imports it actually touches are installed from PyPI.
WANTED = ("google_adk-", "adk_submission-", "adk_eval_core-", "swegemma-")
NO_DEPS = ("swegemma-", "adk_eval_core-")
LIGHT_DEPS = ("rich", "cachetools", "networkx", "python-dotenv", "docker")


def kaggle() -> str:
    """The kaggle CLI from the local venv if present, else whatever is on PATH."""
    local = ROOT / ".venv" / "Scripts" / "kaggle.exe"
    return str(local) if local.is_file() else "kaggle"


def run(args: list[str]) -> str:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"command failed: {' '.join(args)}\n{result.stderr.strip()}")
    return result.stdout


def list_wheels() -> list[str]:
    """Every .whl currently published in the dataset, paging through the API."""
    names: list[str] = []
    token = ""
    while True:
        args = [kaggle(), "datasets", "files", DATASET, "--page-size", "200", "-v"]
        if token:
            args += ["--page-token", token]
        out = run(args)
        token = ""
        body = []
        for line in out.splitlines():
            if line.startswith("Next Page Token = "):
                token = line.split(" = ", 1)[1].strip()
            elif not line.strip():
                continue
            elif line.lower().startswith("warning:"):
                continue  # the CLI prints its version nag to stdout, ahead of the CSV
            elif not body and not line.startswith("name,"):
                continue  # ignore anything before the header row
            else:
                body.append(line)
        for row in csv.DictReader(io.StringIO("\n".join(body))):
            name = (row.get("name") or "").strip()
            if name.endswith(".whl"):
                names.append(name)
        if not token:
            return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--install", action="store_true", help="pip install after downloading")
    args = parser.parse_args()

    available = list_wheels()
    picked: list[str] = []
    for prefix in WANTED:
        matches = sorted(n for n in available if n.startswith(prefix))
        if not matches:
            print(f"WARNING: no wheel named {prefix}* in {DATASET}")
            continue
        picked.append(matches[-1])  # highest version string

    VENDOR.mkdir(parents=True, exist_ok=True)
    for name in picked:
        print(f"downloading {name}")
        run([kaggle(), "datasets", "download", DATASET, "-f", name, "-p", str(VENDOR), "-q", "--unzip"])

    print(f"\n{len(picked)} wheel(s) in {VENDOR.relative_to(ROOT)}:")
    for name in picked:
        print(f"  {name}")

    if not args.install:
        print("\nrun with --install to install them into .venv")
        return 0

    python = ROOT / ".venv" / "Scripts" / "python.exe"
    if not python.is_file():
        sys.exit(f"no venv at {python}; create it with:  py -3.12 -m venv .venv")

    full = [str(VENDOR / n) for n in picked if not n.startswith(NO_DEPS)]
    bare = [str(VENDOR / n) for n in picked if n.startswith(NO_DEPS)]
    if full:
        run([str(python), "-m", "pip", "install", "-q", *full])
    if bare:
        run([str(python), "-m", "pip", "install", "-q", "--no-deps", *bare])
    run([str(python), "-m", "pip", "install", "-q", *LIGHT_DEPS])
    print("\ninstalled. verify with:  python scripts/compile_check.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
