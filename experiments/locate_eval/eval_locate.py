"""Offline check of locate.py's file ranking against the gold patches (run in WSL).

    python eval_locate.py LOCATE_PY [--tasks tasks.jsonl] [--repos ~/repos] [--out result.json]

For every public task: check out the task's base commit in a clone of its repository, run
locate.py with the arguments the scout really passed (model_args.json, 20 tasks) or with
arguments a heuristic builds from the issue the way scout.md asks for them (the rest), and record
whether a source file of the gold patch is among locate's TOP SOURCE FILES 1-3.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = {"fastapi/fastapi": "fastapi", "Textualize/rich": "rich", "psf/requests": "requests",
            "encode/httpx": "httpx"}
STOP = {"the", "and", "for", "not", "with", "this", "that", "when", "should", "from", "into",
        "fix", "add", "use", "support", "allow", "bug", "issue", "pull", "request", "type",
        "changes", "description", "checklist", "docs", "documentation", "tests", "test",
        "new", "feature", "other", "default", "args", "code", "check"}


def is_test(path: str) -> bool:
    p = "/" + path
    name = path.rsplit("/", 1)[-1]
    return ("/tests/" in p or "/test/" in p or name.startswith("test_")
            or name.endswith("_test.py") or name == "conftest.py")


def gold_sources(patch: str) -> list[str]:
    files = [l[6:].strip() for l in patch.splitlines() if l.startswith("+++ b/")]
    return [f for f in files if f.endswith(".py") and not is_test(f)]


def heuristic_args(problem: str) -> list[str]:
    text = re.sub(r"<!--.*?-->", " ", problem, flags=re.S)
    # cut the PR template boilerplate and environment dumps
    text = re.split(r"\n#+\s*(Checklist|Type of changes|Environment|Versions?)\b", text)[0]
    title = text.strip().splitlines()[0] if text.strip() else ""
    title = re.sub(r"^[^\w`'\"]+", "", title).strip()
    args: list[str] = []
    if len(title) >= 12:
        args += ["--literal", title]
    for q in re.findall(r"[\"']([^\"'\n]{15,120})[\"']", text)[:2]:
        if " " in q:
            args += ["--literal", q]
    idents: list[str] = []
    for b in re.findall(r"`([^`\n]{2,60})`", text):
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_.]*", b):
            idents.append(tok.split(".")[-1])
    idents += re.findall(r"\b[A-Z][a-z]+[A-Z][A-Za-z]+\b", text)
    idents += re.findall(r"\b[a-z]+_[a-z_]+\b", text)
    idents += [w for w in re.findall(r"[A-Za-z]{4,}", title) if w.lower() not in STOP]
    seen: list[str] = []
    for i in idents:
        if i.lower() not in STOP and i not in seen and len(i) >= 3:
            seen.append(i)
    args += seen[:8]
    args += ["#" + n for n in dict.fromkeys(re.findall(r"#(\d{3,5})\b", text))][:2]
    return args


def top_files(out: str) -> list[str]:
    tops = []
    grab = False
    for line in out.splitlines():
        if line.startswith("TOP SOURCE FILES"):
            grab = True
            continue
        if grab:
            m = re.match(r"\s+\d+\.\s+(\S+)", line)
            if not m:
                break
            tops.append(m.group(1))
    return tops


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("locate")
    ap.add_argument("--tasks", default="/mnt/c/Development/gemma4-agent-starter/data/competition/tasks.jsonl")
    ap.add_argument("--repos", default=os.path.expanduser("~/repos"))
    ap.add_argument("--out", default="")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    a.locate = os.path.abspath(a.locate)
    model_args = json.load(open(os.path.join(HERE, "model_args.json"), encoding="utf-8"))
    tasks = [json.loads(l) for l in open(a.tasks, encoding="utf-8")]
    if a.only:
        keep = set(a.only.split(","))
        tasks = [t for t in tasks if t["instance_id"] in keep]
    tasks.sort(key=lambda t: (t["repo"], t["base_commit"]))
    rows = []
    for t in tasks:
        gold = gold_sources(t["patch"])
        if not gold:
            continue
        repo = os.path.join(a.repos, REPO_DIR[t["repo"]])
        r = subprocess.run(["git", "checkout", "-q", "-f", t["base_commit"]], cwd=repo,
                           capture_output=True, text=True)
        if r.returncode:
            rows.append({"task": t["instance_id"], "error": r.stderr[:200]})
            continue
        subprocess.run(["git", "clean", "-qfdx"], cwd=repo, capture_output=True)
        src = "model" if t["instance_id"] in model_args else "heuristic"
        args = model_args.get(t["instance_id"]) or heuristic_args(t["problem_statement"])
        env = dict(os.environ, SKILL_ROOT=repo)
        out = subprocess.run([sys.executable, a.locate, *args], cwd=repo, env=env,
                             capture_output=True, text=True, timeout=300).stdout
        tops = top_files(out)
        rank = next((i + 1 for i, f in enumerate(tops) if f in gold), 0)
        rows.append({"task": t["instance_id"], "src": src, "rank": rank, "tops": tops,
                     "gold": gold, "args": args})
        print("%-15s %-9s rank=%d  top=%s  gold=%s" % (t["instance_id"], src, rank,
                                                     ",".join(tops), ",".join(gold)), flush=True)
    ok = [r for r in rows if "rank" in r]
    for label, sel in (("all", ok), ("model", [r for r in ok if r["src"] == "model"]),
                       ("heuristic", [r for r in ok if r["src"] == "heuristic"])):
        for repo in ("", "fastapi", "rich", "requests"):
            s = [r for r in sel if r["task"].startswith(repo)]
            if not s:
                continue
            t1 = sum(r["rank"] == 1 for r in s)
            t3 = sum(r["rank"] >= 1 for r in s)
            print("%-9s %-8s n=%3d  top1 %3d (%2.0f%%)  top3 %3d (%2.0f%%)" % (
                label, repo or "all", len(s), t1, 100 * t1 / len(s), t3, 100 * t3 / len(s)))
    if a.out:
        json.dump(rows, open(a.out, "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
