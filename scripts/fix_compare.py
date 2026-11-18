"""Compare failed agent patches with gold patches across all local runs.

Usage: python scripts/fix_compare.py . TASKS_JSONL OUT_JSON   (classifies every failed run in runs/)
"""
import glob, json, os, re, sys
from collections import Counter, defaultdict

ROOT = sys.argv[1]
TASKS = {json.loads(l)["instance_id"]: json.loads(l) for l in open(sys.argv[2], encoding="utf-8")}
TEST = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)")


def hunks(patch):
    out, cur = defaultdict(list), None
    plus = minus = 0
    for line in patch.splitlines():
        m = re.match(r"^\+\+\+ (?:b/)?(\S+)", line)
        if m:
            p = m.group(1)
            cur = p if p.endswith(".py") and not TEST.search(p) and not p.startswith("build/") else None
            continue
        if line.startswith("--- "):
            continue
        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", line)
        if m and cur:
            a, n = int(m.group(1)), int(m.group(2) or 1)
            out[cur].append((a, a + max(n, 1) - 1))
            continue
        if cur and line.startswith("+") and not line.startswith("+++"):
            plus += 1
        if cur and line.startswith("-") and not line.startswith("---"):
            minus += 1
    return dict(out), plus, minus


rows = []
for tr in glob.glob(os.path.join(ROOT, "runs", "*", "results", "task_results.jsonl")):
    run = tr.split(os.sep)[-3]
    if "e4b" in run or "gold" in run:
        continue
    for line in open(tr, encoding="utf-8"):
        r = json.loads(line)
        if str(r.get("resolved")) in ("True", "true", "1"):
            continue
        tid = r["instance_id"]
        p = os.path.join(os.path.dirname(tr), r.get("arm", "as_built"), "patches", tid + ".patch")
        patch = open(p, encoding="utf-8", errors="replace").read() if os.path.exists(p) else ""
        ah, ap, am = hunks(patch)
        gh, gp, gm = hunks(TASKS[tid]["patch"])
        if not ah:
            cat = "no source edit"
        elif not set(ah) & set(gh):
            cat = "wrong file"
        else:
            over = any(a <= e + 5 and b >= s - 5 for f in set(ah) & set(gh) for a, b in ah[f] for s, e in gh[f])
            if not over:
                cat = "right file, wrong place"
            elif set(gh) - set(ah):
                cat = "right place, missed a gold file"
            else:
                cat = "right place, wrong fix"
        rows.append(dict(run=run, task=tid, cat=cat, exit=r.get("test_exit_code"), calls=r.get("tool_calls"),
                         secs=r.get("duration_s"), a_files=sorted(ah), g_files=sorted(gh), a_size=(ap, am), g_size=(gp, gm)))

print("failed runs:", len(rows))
for c, n in Counter(r["cat"] for r in rows).most_common():
    ex = Counter(str(r["exit"]) for r in rows if r["cat"] == c)
    print("  %-34s %3d   hidden-test exit codes %s" % (c, n, dict(ex)))
json.dump(rows, open(sys.argv[3], "w"), indent=1)
