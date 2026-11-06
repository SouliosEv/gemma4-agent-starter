"""Build kaggle/eval_subset_other50.json: 50 public tasks that are NOT in eval_subset_fastapi50.json.

Variety for a local run: the fastapi50 subset has been run for k12-k14, so a new config measured
on the same 50 tasks partly measures how well the prompt was tuned to them. This takes the 79
other public tasks, drops the ones whose gold patch fails in the scorer-like sandbox
(runs/gold_v1/gold_patch_check.csv), and picks 50 with a fixed seed, stratified by repository in
proportion to what is left.

Usage:
    python scripts/make_subset_other50.py [--n 50] [--seed 7]
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "data" / "competition" / "tasks.jsonl"
USED = ROOT / "kaggle" / "eval_subset_fastapi50.json"
GOLD = ROOT / "runs" / "gold_v1" / "gold_patch_check.csv"
OUT = ROOT / "kaggle" / "eval_subset_other50.json"


def gold_failures() -> set[str]:
    if not GOLD.exists():
        print(f"note: {GOLD.relative_to(ROOT)} not found, no gold filter applied")
        return set()
    rows = list(csv.DictReader(open(GOLD, encoding="utf-8")))
    id_col = next(c for c in rows[0] if "instance" in c or c == "id")
    ok_col = next(c for c in rows[0] if c in ("resolved", "passed", "ok", "gold_passed"))
    return {r[id_col] for r in rows if str(r[ok_col]).strip().lower() not in ("true", "1", "yes")}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    ids = [json.loads(line)["instance_id"] for line in open(TASKS, encoding="utf-8") if line.strip()]
    used = set(json.load(open(USED, encoding="utf-8")))
    bad = gold_failures()
    pool = [i for i in ids if i not in used and i not in bad]
    by_repo: dict[str, list[str]] = defaultdict(list)
    for i in pool:
        by_repo[i.split("_")[0]].append(i)

    n = min(args.n, len(pool))
    quota = {r: round(n * len(v) / len(pool)) for r, v in by_repo.items()}
    while sum(quota.values()) > n:
        quota[max(quota, key=lambda r: quota[r])] -= 1
    while sum(quota.values()) < n:
        quota[max(by_repo, key=lambda r: len(by_repo[r]) - quota[r])] += 1

    rng = random.Random(args.seed)
    picked = []
    for repo in sorted(by_repo):
        picked += sorted(rng.sample(sorted(by_repo[repo]), quota[repo]))
    OUT.write_text(json.dumps(picked) + "\n", encoding="utf-8")
    print(f"pool {len(pool)} (public {len(ids)}, minus {len(used)} in fastapi50, minus "
          f"{len(bad & set(ids) - used)} gold failures {sorted(bad)}): {dict(Counter(i.split('_')[0] for i in pool))}")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(picked)} tasks {dict(Counter(i.split('_')[0] for i in picked))}")


if __name__ == "__main__":
    main()
