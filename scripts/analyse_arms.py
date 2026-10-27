"""Read a multi-arm run from runs/<name>/ and print the paired comparison.

The headline rate on 20 tasks is almost never readable on its own - one task is 0,05 and
the noise band is about two tasks. What IS readable is the pairing: every arm saw the same
tasks in the same session, so the tasks that flipped between two arms say more than their
rates do.

Reported per arm:
  resolved          tasks whose hidden tests passed
  real_edits        patches that changed real source, not just a scratch file. The plain
                    "empty patch" count misled us once: patches holding only a repro script
                    written into /workspace were never fixes.
  conversion        resolved / real_edits - precision, once it commits to an edit
  timeouts          tasks that hit the session clock

    python scripts/analyse_arms.py runs/k9
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

SCRATCH = re.compile(r"repro|scratch|tmp_|debug|test_issue")


def touched_real_source(patch_path: Path) -> bool:
    if not patch_path.is_file():
        return False
    text = patch_path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return False
    files = [m.strip() for m in re.findall(r"^\+{3} b/(.+)$", text, re.M)]
    files = [f for f in files if f != "/dev/null"]
    return any(not SCRATCH.search(f) for f in files)


def load_rows(run_dir: Path) -> list[dict]:
    jsonl = run_dir / "results" / "task_results.jsonl"
    if jsonl.is_file():
        rows = [json.loads(line) for line in jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
        if rows:
            return rows
    partial = run_dir / "eval_rows_partial.json"
    if partial.is_file():
        return json.loads(partial.read_text(encoding="utf-8"))
    summary = run_dir / "eval_summary.json"
    if summary.is_file():
        return json.loads(summary.read_text(encoding="utf-8")).get("rows", [])
    raise SystemExit(f"no results found under {run_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()

    rows = load_rows(args.run_dir)
    for r in rows:
        arm = r.get("arm", "single")
        r["arm"] = arm
        r["real_edit"] = touched_real_source(
            args.run_dir / "results" / arm / "patches" / f"{r['instance_id']}.patch"
        )

    arms: list[str] = []
    for r in rows:
        if r["arm"] not in arms:
            arms.append(r["arm"])

    print(f"{'arm':16} {'n':>3} {'resolved':>9} {'rate':>6} {'real_edits':>11} "
          f"{'conv':>6} {'timeouts':>9} {'med_calls':>10} {'med_s':>6}")
    for arm in arms:
        g = [r for r in rows if r["arm"] == arm]
        res = sum(1 for r in g if r["resolved"])
        real = sum(1 for r in g if r["real_edit"])
        touts = sum(1 for r in g if "session timeout" in str(r.get("error", "")).lower())
        conv = res / real if real else 0.0
        print(f"{arm:16} {len(g):3d} {res:9d} {res / len(g):6.3f} {real:11d} "
              f"{conv:6.2f} {touts:9d} "
              f"{statistics.median(r['tool_calls'] for r in g):10.0f} "
              f"{statistics.median(r['duration_s'] for r in g):6.0f}")

    tasks = sorted({r["instance_id"] for r in rows})
    by = {(r["arm"], r["instance_id"]): r for r in rows}

    print()
    print("PAIRED BY TASK  (R = resolved, e = real edit only, . = nothing, - = not run)")
    print(f"{'task':20} " + " ".join(f"{a.split('_')[0]:>4}" for a in arms))
    for t in tasks:
        cells = []
        for a in arms:
            r = by.get((a, t))
            cells.append("-" if r is None else "R" if r["resolved"] else "e" if r["real_edit"] else ".")
        print(f"{t:20} " + " ".join(f"{c:>4}" for c in cells))

    if len(arms) >= 2:
        base = arms[0]
        print()
        print(f"FLIPS AGAINST {base}")
        for other in arms[1:]:
            won = [t for t in tasks
                   if by.get((other, t), {}).get("resolved") and not by.get((base, t), {}).get("resolved")]
            lost = [t for t in tasks
                    if by.get((base, t), {}).get("resolved") and not by.get((other, t), {}).get("resolved")]
            print(f"  {other:16} +{len(won)} -{len(lost)}")
            if won:
                print(f"{'':20}gained: {', '.join(won)}")
            if lost:
                print(f"{'':20}lost:   {', '.join(lost)}")

    print()
    n = len({r["instance_id"] for r in rows})
    print(f"one task = {1 / n:.3f} on {n} tasks; a gap under 3 tasks is not readable.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
