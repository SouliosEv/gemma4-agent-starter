"""Print what the harness really runs for submission/configs/sampling.yaml.

What we write in sampling.yaml is not what the agent runs: adk_submission merges it with
the organisers' defaults and fills in anything we left out. A missing thinking_budget is
filled from those defaults, so `include_thoughts: false` alone does NOT disable thinking -
it leaves the budget in place and merely hides and discards the thoughts. That cost us
k3 to k8. This script is the two-second check that would have caught it.

    python scripts/resolve_sampling.py
    python scripts/resolve_sampling.py --file some/other/sampling.yaml
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = ROOT / "submission" / "configs" / "sampling.yaml"


def resolve(path: Path) -> tuple[dict, dict]:
    from swegemma.config import build_submission_limits

    _, constraints = build_submission_limits()
    written = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    resolved = constraints.validate_config(dict(written), "swe_coder")
    return written, resolved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    args = parser.parse_args()

    if not args.file.is_file():
        print(f"no such file: {args.file}", file=sys.stderr)
        return 1

    try:
        written, resolved = resolve(args.file)
    except Exception as exc:
        print(f"REJECTED by the compiler: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"--- {args.file.resolve().relative_to(ROOT)} as written ---")
    print(yaml.safe_dump(written, sort_keys=False).rstrip())
    print()
    print("--- as the harness resolves it ---")
    print(yaml.safe_dump(resolved, sort_keys=False).rstrip())
    print()

    cap = resolved.get("max_output_tokens")
    budget = (resolved.get("thinking_config") or {}).get("thinking_budget")
    include = (resolved.get("thinking_config") or {}).get("include_thoughts")
    if cap is not None and budget is not None:
        room = cap - budget
        print(f"output cap {cap}, thinking budget {budget} -> room for the answer: {room}")
        if room <= 0:
            print(
                "  WARNING: the thinking budget consumes the entire output cap. Raise\n"
                "  max_output_tokens or lower thinking_budget.",
                file=sys.stderr,
            )
            return 1
        if budget > 0 and include is False:
            print(
                "  WARNING: thinking is ON (budget > 0) but include_thoughts is false, so\n"
                "  adk_submission strips the reasoning from each reply and deletes it from\n"
                "  the history on every later request - the agent cannot build on its own\n"
                "  reasoning. Set thinking_budget: 0 to really disable thinking, or\n"
                "  include_thoughts: true to keep it.",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
