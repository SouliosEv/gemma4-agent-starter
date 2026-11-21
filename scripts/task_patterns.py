"""What do the hidden tests need that the issue does not say? Per task, solved vs never solved."""
import collections, csv, glob, json, os, re, sys

SP = os.path.dirname(os.path.abspath(sys.argv[2]))  # usage: task_patterns.py REPO TASKS_JSONL (writes patterns.json next to it)
REPO = sys.argv[1]
T = {}
for l in open(sys.argv[2], encoding="utf-8"):
    d = json.loads(l)
    T[d["instance_id"]] = d


def per_file(p):
    """file -> (added lines, removed lines, context lines)"""
    out = collections.defaultdict(lambda: ([], [], []))
    f = None
    for line in (p or "").splitlines():
        if line.startswith("+++ "):
            f = line[4:].removeprefix("b/")
        elif line.startswith("--- ") or line.startswith("@@"):
            continue
        elif f and line[:1] == "+":
            out[f][0].append(line[1:])
        elif f and line[:1] == "-":
            out[f][1].append(line[1:])
        elif f and line[:1] == " ":
            out[f][2].append(line[1:])
    return out


def is_src(f):
    return f.endswith(".py") and not re.search(r"(^|/)tests?/|test_|conftest", f)


runs = collections.defaultdict(list)
apatch = collections.defaultdict(list)
for f in glob.glob(os.path.join(REPO, "runs/*/eval_results.csv")):
    if "gold" in f:
        continue
    base = os.path.dirname(f)
    for r in csv.DictReader(open(f, encoding="utf-8")):
        t = r["instance_id"]
        runs[t].append(r["resolved"] == "True")
        pp = glob.glob(os.path.join(base, "results", r.get("arm", "*") or "*", "patches", t + ".patch")) \
            or glob.glob(os.path.join(base, "results", "**", "patches", t + ".patch"), recursive=True)
        if pp:
            apatch[t].append(open(pp[0], encoding="utf-8", errors="replace").read())

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
PYKW = set("""False None True and as assert async await break class continue def del elif else except finally for
from global if import in is lambda nonlocal not or pass raise return try while with yield self cls str int list dict
tuple set bool float bytes object type print len isinstance pytest raises match assert_called client response
json status_code test app get post put delete fixture mark parametrize monkeypatch tmp_path value
""".split())

rows = []
for t, d in sorted(T.items()):
    gold = per_file(d["patch"])
    tests = per_file(d["test_patch"])
    issue = d["problem_statement"]
    issue_ids = set(IDENT.findall(issue))
    g_add = "\n".join(l for f, (a, r, c) in gold.items() if is_src(f) for l in a)
    g_old = "\n".join(l for f, (a, r, c) in gold.items() if is_src(f) for l in r + c)
    t_add = "\n".join(l for f, (a, r, c) in tests.items() for l in a)
    test_imports = set()
    for m in re.finditer(r"^\s*from\s+([\w.]+)\s+import\s+\(?([^)\n]+)", t_add, re.M):
        if m.group(1).split(".")[0] in ("pytest", "typing", "unittest", "dataclasses", "pathlib", "inline_snapshot"):
            continue
        for n in m.group(2).split(","):
            n = n.split(" as ")[0].strip()
            if IDENT.fullmatch(n):
                test_imports.add(n)
    # names the tests use via attribute or keyword: .name( and name=
    used = set(re.findall(r"\.([A-Za-z_]\w{2,})\(", t_add)) | set(re.findall(r"[(,]\s*([a-z_]\w{2,})=", t_add)) | test_imports
    used -= PYKW
    new_in_gold = {n for n in used if re.search(r"\b%s\b" % re.escape(n), g_add) and not re.search(r"\b%s\b" % re.escape(n), g_old)}
    not_in_issue_new = {n for n in new_in_gold if n not in issue_ids}
    # strings the tests compare: match="...", == "...", in "..."
    msgs = re.findall(r"match=[rf]?[\"']([^\"']{8,})[\"']", t_add)
    msgs_in_issue = [m for m in msgs if m[:20].lower() in issue.lower()]
    # exceptions/warnings the tests expect
    expects = set(re.findall(r"pytest\.(?:raises|warns)\(\s*([\w.]+)", t_add))
    gold_src_lines = sum(len(a) + len(r) for f, (a, r, c) in gold.items() if is_src(f))
    gfiles = {f for f in gold if is_src(f)}
    afiles = collections.Counter()
    for ap in apatch[t]:
        for f in per_file(ap):
            if is_src(f):
                afiles[f] += 1
    hit = sum(1 for ap in apatch[t] if gfiles & {f for f in per_file(ap) if is_src(f)})
    links = len(re.findall(r"https?://\S+|#\d{3,6}", issue))
    rows.append(dict(task=t, n=len(runs[t]), solved=sum(runs[t]), lines=gold_src_lines, nfiles=len(gfiles),
                     issue_chars=len(issue), links=links, new_names=sorted(not_in_issue_new),
                     msgs=len(msgs), msgs_in_issue=len(msgs_in_issue), expects=sorted(expects),
                     gold_file_hit=hit, gfiles=sorted(gfiles), afiles=afiles.most_common(3),
                     title=issue.strip().splitlines()[0][:110] if issue.strip() else ""))

json.dump(rows, open(os.path.join(SP, "patterns.json"), "w", encoding="utf-8"), indent=1, default=str)


def grp(r):
    if not r["n"]:
        return "untested"
    return "solved" if r["solved"] else "never"


G = collections.defaultdict(list)
for r in rows:
    G[grp(r)].append(r)
print("%-9s %4s %8s %8s %9s %10s %10s %10s %10s" % ("group", "n", "lines", "issue", "links>0", "newname>0",
                                                         "msg-test", "msg-issue", "goldfile"))
for g in ("solved", "never", "untested"):
    rs = G[g]
    if not rs:
        continue
    med = lambda k: sorted(r[k] for r in rs)[len(rs) // 2]
    print("%-9s %4d %8d %8d %8.0f%% %9.0f%% %9.0f%% %9.0f%% %9.0f%%" % (
        g, len(rs), med("lines"), med("issue_chars"),
        100 * sum(r["links"] > 0 for r in rs) / len(rs),
        100 * sum(bool(r["new_names"]) for r in rs) / len(rs),
        100 * sum(r["msgs"] > 0 for r in rs) / len(rs),
        100 * sum(r["msgs"] > 0 and r["msgs_in_issue"] == r["msgs"] for r in rs) / max(1, sum(r["msgs"] > 0 for r in rs)),
        100 * sum(r["gold_file_hit"] > 0 for r in rs) / len(rs)))
