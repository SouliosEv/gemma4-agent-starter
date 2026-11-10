#!/usr/bin/env python3
"""One row per (run, task) of the 31B agent: the outcome plus features of what the agent did.

Input: runs/<run>/results/ (task_results.jsonl, <arm>/tools/*.json, <arm>/traces/*.json,
<arm>/patches/*.patch) and data/competition/tasks.jsonl. Output: analysis/run_features.csv,
read by analysis/success_factors.ipynb.

Only runs in the scorer-like sandbox (2026-10-31 on) with the 31B model and known budgets.
Rows where the agent made 0 tool calls are dropped: they measure the infrastructure (k19: vLLM
hung after task 10 and every later task made 0 calls), not the agent. The harness also writes
"Agent exceeded session timeout" / "turns budget" into `error`; that is the agent using up its
budget - behaviour - so those rows stay, flagged in b_session_timeout / b_turns_exhausted.

Feature groups (prefix in the CSV):
  t_  the task, known before the agent starts (repo, issue size)
  b_  the agent's behaviour, known when it submits (checks, edits, budget use)
  o_  oracle: derived from the gold patch, unknown to the agent - for analysis only
Pure stdlib, so it runs on Windows despite Smart App Control.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "runs"
TASKS = ROOT / "data" / "competition" / "tasks.jsonl"
OUT = ROOT / "analysis" / "run_features.csv"

# run -> (time cap in minutes, call cap), from eval_config.yaml at the time (CLAUDE.md, experiments.md)
RUN_CAPS = {
    "k12_fastapi50": (7.5, 39),
    "k13_fastapi50": (6.0, 39),
    "k14_fastapi50": (6.0, 39),
    "k19_other50": (7.5, 33),
    "k20_smoke10": (7.5, 33),
    "k20_smoke10b_v20": (7.5, 33),
    "k20_smoke7_v21": (7.5, 33),
    "k21_smoke7_v22": (7.5, 33),
}
RT_SCRIPTS = ("locate.py", "show.py", "baseline.py", "probe.py", "replace.py", "install.py")
TEST_PATH = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)")


def load_tasks() -> dict:
    tasks = {}
    for line in TASKS.open(encoding="utf-8"):
        t = json.loads(line)
        tasks[t["instance_id"]] = t
    return tasks


def patch_files(diff: str) -> list[str]:
    return re.findall(r"^diff --git a/(\S+) b/", diff, flags=re.MULTILINE) or \
        re.findall(r"^\+\+\+ b/(\S+)", diff, flags=re.MULTILINE)


def patch_lines(diff: str) -> tuple[int, int]:
    added = sum(1 for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    return added, removed


def _set(v) -> bool:
    # The tool log stores a missing error as the string 'None'.
    return v not in (None, "", "None")


def text_of(entry: dict) -> str:
    return str(entry["error"] if _set(entry.get("error")) else entry.get("result") or "")


def is_error(entry: dict) -> bool:
    r = str(entry.get("result") or "")
    return _set(entry.get("error")) or "'status': 'error'" in r or '"status": "error"' in r


def classify(entry: dict) -> str:
    """edit / baseline / pytest / pycheck / locate / look / submit / other."""
    tool, args = entry.get("tool", ""), str(entry.get("args", ""))
    if tool in ("edit_file", "write_file") or "replace.py" in args:
        return "edit"
    if tool == "submit_patch":
        return "submit"
    if "baseline.py" in args:
        return "baseline"
    if "locate.py" in args:
        return "locate"
    if tool in ("run_command", "run_skill_script"):
        if "pytest" in args:
            return "pytest"
        if re.search(r"\bpython3?\b", args) and not any(s in args for s in RT_SCRIPTS):
            return "pycheck"   # a reproduction or a python -c check
        return "look"
    if tool in ("read_file", "get_status"):
        return "look"
    return "other"


def locate_top(log: list[dict]) -> list[str]:
    """The ranked source files of the first locate.py call, if any."""
    for e in log:
        if classify(e) == "locate":
            m = re.search(r"TOP SOURCE FILES[^\n]*\n((?:\s+\d+\.\s+\S+[^\n]*\n?)+)",
                          text_of(e).replace("\\n", "\n"))
            if m:
                return re.findall(r"\d+\.\s+(\S+)", m.group(1))
    return []


def trace_tokens(path: Path) -> list[int]:
    try:
        t = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [s["metrics"]["completion_tokens"] for s in t.get("steps", [])
            if s.get("source") == "agent" and s.get("metrics")]


def row_for(run: str, r: dict, tasks: dict) -> dict | None:
    if not r.get("tool_calls"):
        return None
    tid, arm = r["instance_id"], r.get("arm") or "as_built"
    base = RUNS / run / "results" / arm
    try:
        log = json.loads((base / "tools" / f"{tid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    log = sorted(log, key=lambda e: e.get("call", 0))
    kinds = [classify(e) for e in log]
    checks = {"baseline", "pytest", "pycheck"}
    # Only edits that went through: a refused write_file (/tmp is outside /workspace) or an
    # edit_file whose old_string did not match changes nothing (11 of 13 timed-out runs with
    # an empty patch had no successful edit at all).
    edit_idx = [i for i, (e, k) in enumerate(zip(log, kinds)) if k == "edit" and not is_error(e)]
    check_idx = [i for i, k in enumerate(kinds) if k in checks]
    last_base = [text_of(e) for e, k in zip(log, kinds) if k == "baseline"]
    verdict = last_base[-1] if last_base else ""
    diff_path = base / "patches" / f"{tid}.patch"
    diff = diff_path.read_text(encoding="utf-8", errors="replace") if diff_path.exists() else ""
    files = patch_files(diff)
    src_files = [f for f in files if not TEST_PATH.search(f) and not f.startswith(("build/", "tmp/"))]
    added, removed = patch_lines(diff)
    top = locate_top(log)
    toks = trace_tokens(base / "traces" / f"trace_{tid}.json")
    task = tasks.get(tid, {})
    issue = task.get("problem_statement", "") or ""
    gold_files = patch_files(task.get("patch", "") or "")
    gold_added, gold_removed = patch_lines(task.get("patch", "") or "")
    test_files = patch_files(task.get("test_patch", "") or "")
    time_cap, call_cap = RUN_CAPS[run]
    first_edit = edit_idx[0] + 1 if edit_idx else None
    return {
        "run": run, "task": tid, "resolved": int(bool(r["resolved"])),
        # task, known at the start
        "t_repo": tid.split("_")[0],
        "t_issue_chars": len(issue),
        "t_issue_has_traceback": int("Traceback" in issue),
        "t_issue_has_code": int("```" in issue),
        # behaviour, known at submit time
        "b_calls": r["tool_calls"],
        "b_call_frac": round(r["tool_calls"] / call_cap, 3),
        "b_time_frac": round(r["duration_s"] / (time_cap * 60), 3),
        "b_hit_call_cap": int(r["tool_calls"] >= call_cap),
        "b_hit_clock": int(r["duration_s"] >= time_cap * 60 - 20),
        "b_session_timeout": int("session timeout" in (r.get("error") or "")),
        "b_turns_exhausted": int("turns budget" in (r.get("error") or "")),
        "b_first_edit_frac": round(first_edit / call_cap, 3) if first_edit else None,
        "b_edited": int(bool(edit_idx)),
        "b_n_edits": len(edit_idx),
        "b_edit_errors": sum(1 for e, k in zip(log, kinds) if k == "edit" and is_error(e)),
        "b_n_baseline": kinds.count("baseline"),
        "b_n_pytest": kinds.count("pytest"),
        "b_n_pycheck": kinds.count("pycheck"),
        "b_any_check": int(bool(check_idx)),
        "b_checked_after_last_edit": int(bool(edit_idx and check_idx and check_idx[-1] > edit_idx[-1])),
        "b_last_verdict_regress": int("VERDICT: regressions" in verdict),
        "b_last_verdict_clean": int("VERDICT: no regressions" in verdict),
        "b_look_frac": round(kinds.count("look") / max(1, len(kinds)), 3),
        "b_submitted": int("submit" in kinds),
        "b_patch_files": len(src_files),
        "b_patch_added": added,
        "b_patch_removed": removed,
        "b_patch_touches_tests": int(any(TEST_PATH.search(f) for f in files)),
        "b_edit_in_locate_top1": int(bool(top and src_files and top[0] in src_files)),
        "b_edit_in_locate_top3": int(bool(top and set(top[:3]) & set(src_files))),
        "b_think_cap_hit": int(bool(toks) and max(toks) >= 3800),
        "b_think_tokens_median": sorted(toks)[len(toks) // 2] if toks else None,
        "b_think_tokens_total": sum(toks) if toks else None,
        # oracle, from the gold patch - never available to the agent
        "o_gold_files": len(gold_files),
        "o_gold_lines": gold_added + gold_removed,
        "o_hidden_test_files": len(test_files),
        "o_edited_gold_file": int(bool(set(src_files) & set(gold_files))),
    }


def main() -> int:
    tasks = load_tasks()
    rows, dropped = [], 0
    for run in RUN_CAPS:
        f = RUNS / run / "results" / "task_results.jsonl"
        if not f.exists():
            print(f"missing {f}")
            continue
        last = {}
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                last[r["instance_id"]] = r   # a re-run of a task replaces the earlier row
        for r in last.values():
            row = row_for(run, r, tasks)
            if row is None:
                dropped += 1
            else:
                rows.append(row)
    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    solved = sum(r["resolved"] for r in rows)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(rows)} rows ({solved} solved), "
          f"{len({r['task'] for r in rows})} distinct tasks, {dropped} rows dropped (0 calls)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
