"""Print one public task as a story: the issue, the gold patch, the hidden tests, and what our
agent did with it in every local run under runs/ that contains it.

usage: python scripts/show_task.py fastapi_14430 [--no-tests] [--calls]
  --no-tests  skip the hidden test patch (long for fastapi)
  --calls     also print each tool call's arguments and the start of its result

Reads only data/competition/tasks.jsonl and runs/*/results/; runs nothing.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "data" / "competition" / "tasks.jsonl"
RUNS = ROOT / "runs"
BAR = "=" * 78


def files_of(patch: str) -> list[str]:
    return sorted(set(re.findall(r"^\+\+\+ b/(\S+)", patch, re.M)))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("task")
    ap.add_argument("--no-tests", action="store_true")
    ap.add_argument("--calls", action="store_true")
    a = ap.parse_args()

    task = next((json.loads(l) for l in TASKS.open(encoding="utf-8")
                 if json.loads(l)["instance_id"] == a.task), None)
    if task is None:
        print(f"no task {a.task} in {TASKS}")
        return 1
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print(BAR)
    print(f"{task['instance_id']}  ({task['repo']} @ {task['base_commit'][:10]}, {task.get('created_at', '')[:10]})")
    print(BAR)
    print("ISSUE - all the agent gets:\n")
    print(task["problem_statement"].strip())
    if task.get("hints_text", "").strip():
        print("\nHINTS (not shown to the agent):\n" + task["hints_text"].strip())

    print("\n" + BAR)
    gold_files = files_of(task["patch"])
    print(f"GOLD PATCH - the reference fix ({len(gold_files)} files: {', '.join(gold_files)}):\n")
    print(task["patch"].rstrip())

    if not a.no_tests:
        print("\n" + BAR)
        print(f"HIDDEN TESTS - applied by the grader ({', '.join(files_of(task['test_patch']))}):\n")
        print(task["test_patch"].rstrip())

    found = False
    for res in sorted(RUNS.glob("*/results/task_results.jsonl")):
        for line in res.open(encoding="utf-8"):
            row = json.loads(line)
            if row["instance_id"] != a.task:
                continue
            found = True
            # Runs before k11 wrote no 'arm' field; their only arm directory holds the patches.
            arm = row.get("arm") or next(d.name for d in res.parent.iterdir()
                                         if (d / "patches" / f"{a.task}.patch").is_file())
            arm_dir = res.parent / arm
            print("\n" + BAR)
            print(f"OUR AGENT in {res.parent.parent.name} / {arm}: resolved={row['resolved']} "
                  f"calls={row['tool_calls']} {row['duration_s']}s {row.get('error') or ''}")
            patch_f = arm_dir / "patches" / f"{a.task}.patch"
            patch = patch_f.read_text(encoding="utf-8") if patch_f.is_file() else ""
            mine = files_of(patch)
            hit = sorted(set(mine) & set(gold_files))
            print(f"  files edited: {', '.join(mine) or '(none)'}   overlap with gold: {', '.join(hit) or 'NONE'}")
            tools_f = arm_dir / "tools" / f"{a.task}.json"
            if tools_f.is_file():
                calls = json.loads(tools_f.read_text(encoding="utf-8"))
                print(f"  {len(calls)} tool calls:")
                for c in calls:
                    arg = c["args"].replace("\n", " ")
                    print(f"   {c['call']:>2} {c['secs']:>5}s {c['tool']:<16} {arg[:110]}")
                    if a.calls:
                        print(f"        -> {(c['error'] or c['result']).replace(chr(10), ' | ')[:300]}")
            if patch:
                print("\n  AGENT PATCH:\n" + "\n".join("  " + l for l in patch.rstrip().splitlines()))
    if not found:
        print("\n(no local run under runs/ contains this task)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
