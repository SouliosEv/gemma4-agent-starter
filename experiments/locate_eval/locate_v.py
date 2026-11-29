"""Locate the code an issue is about, in one call.

    locate.py [--literal TEXT ...] IDENT [IDENT ...] [#1234 ...]

    --literal TEXT  an exact string from the issue, usually an error message (repeatable)
    IDENT           identifiers and distinctive words from the issue
    #1234           a PR or issue the issue cites

Prints where each literal occurs, what a cited PR changed, the source files ranked by the words
of the issue, where the identifiers are defined, the densest region of the top file with its
git blame history, and the most related test files.
"""
from __future__ import annotations

import argparse
import math
import os
import re
import subprocess
import sys
import time

def _find_root():
    """The repository root: /workspace, or the directory the command started in."""
    for cand in (os.environ.get("SKILL_ROOT"), "/workspace", os.environ.get("PWD")):
        if cand and os.path.isdir(os.path.join(cand, ".git")):
            return cand
    return os.environ.get("SKILL_ROOT") or "/workspace"


ROOT = _find_root()
MAX_OUT = 4600
MAX_IDENTS = 12

USAGE = """locate: how to call it
  run_skill_script(skill_name="repo-tools", file_path="scripts/locate.py", args=["--literal", "exact message from the issue", "IdentifierA", "IdentifierB", "word", "#1234"])
  --literal  each message quoted in the issue, as its own --literal, copied exactly
  then       identifiers and distinctive words from the description and the traceback -
             never from pasted environment or version dumps, they drown the ranking
  #1234      every #1234, .../pull/1234 or .../issues/1234 in the issue, exactly as written:
             a cited PR is in the git history, and the output shows what it changed"""

BY_HAND = ("BY HAND: git grep -nF \"<literal>\" finds a message; git grep -c -w <Ident> ranks files; "
           "git blame -L <start>,<end> --date=short -- <file> shows who wrote lines and why.")

NEXT = """NEXT
  1. If the issue has code that reproduces the problem, run it inline in one call (no file):
     python - <<'EOF' 2>&1 | tail -40   (tail: the error is in a traceback's last lines)
     ...the issue's code...
     EOF
     If the traceback names other lines than BEST REGION, git blame -L <start>,<end> --date=short -- <file> those.
     No runnable code in the issue: skip this, do not invent one.
  2. Read BEST REGION and the first RELATED TEST FILE. The region is where to start reading, not
     necessarily the bug line. The test's fixtures, naming and assertion style are what the hidden
     test was written against; read it for the behaviour next to the one the issue describes.
  Never git log -p or bare git log (output is cut at 5000 chars); never print a whole large file
  or the repository tree."""

NON_LIBRARY = re.compile(
    r"(^|/)(benchmarks?|examples?|demos?|scripts|tools|vendor|third_party|docs)/|(^|/)[^/]*_data/"
    r"|(^|/)(__main__|setup|noxfile|tasks)\.py$"
)

CODE_STOP = {
    "self", "cls", "none", "true", "false", "return", "import", "from", "def", "class",
    "the", "and", "for", "not", "with",
}
PROSE_STOP = CODE_STOP | {
    "this", "that", "are", "was", "but", "when", "should", "would", "could", "must",
    "will", "can", "cannot", "does", "have", "has", "been", "into", "than", "then",
    "also", "only", "error", "issue", "value", "values", "type", "test", "tests",
    "expected", "actual", "result", "output", "input", "object", "invalid", "found",
}


def git(*args: str, timeout: int = 30) -> str:
    try:
        r = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        return r.stdout
    except Exception:
        return ""


def is_test(path: str) -> bool:
    p = "/" + path
    name = path.rsplit("/", 1)[-1]
    return (
        "/tests/" in p or "/test/" in p or "/testing/" in p
        or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"
    )


def parse_grep(out: str) -> list[tuple[str, int, str]]:
    hits = []
    for line in out.splitlines():
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[1].isdigit():
            hits.append((parts[0], int(parts[1]), parts[2].strip()))
    return hits


def grep_literal(text: str) -> tuple[list[tuple[str, int, str]], str]:
    """Exact match, then case-insensitive, then the longest fragments of the literal."""
    text = text.strip().splitlines()[0] if text.strip() else ""
    if not text:
        return [], ""
    hits = parse_grep(git("grep", "-n", "-I", "-F", "-e", text, "--", "*.py"))
    if hits:
        return hits, "exact"
    hits = parse_grep(git("grep", "-n", "-I", "-i", "-F", "-e", text, "--", "*.py"))
    if hits:
        return hits, "case-insensitive"
    pieces = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"[^A-Za-z_ ]+", text)]
    pieces = sorted({p for p in pieces if len(p) >= 10}, key=len, reverse=True)[:3]
    for piece in pieces:
        hits = parse_grep(git("grep", "-n", "-I", "-F", "-e", piece, "--", "*.py"))
        if hits:
            return hits, "fragment %r" % piece
    return [], "no match"


def split_idents(explicit: list[str], literals: list[str]) -> list[str]:
    """Explicit identifiers first, so the cap never drops one for a word of prose."""
    seen: list[str] = []
    for raw, stop, min_len in ((explicit, CODE_STOP, 3), (literals, PROSE_STOP, 4)):
        for tok in raw:
            for part in re.split(r"[^A-Za-z0-9_]+", tok):
                numeric_ok = stop is CODE_STOP and len(part) >= 3
                if (len(part) >= min_len and (numeric_ok or not part.isdigit())
                        and part.lower() not in stop and part not in seen):
                    seen.append(part)
    return seen[:MAX_IDENTS]


def count_word(ident: str) -> dict[str, int]:
    res = {}
    for line in git("grep", "-c", "-w", "-F", "-e", ident, "--", "*.py").splitlines():
        f, _, c = line.rpartition(":")
        if c.isdigit():
            res[f] = int(c)
    return res


def stems(word: str) -> list[str]:
    """Other forms of a prose word: escaping -> escape, fonts -> font, headers -> header."""
    w = word
    out = []
    if not w.isalpha() or len(w) < 5 or w != w.lower():
        return out
    if w.endswith("ing") and len(w) > 6:
        out += [w[:-3], w[:-3] + "e"]
    elif w.endswith("ed") and len(w) > 5:
        out += [w[:-2], w[:-1]]
    elif w.endswith("ies") and len(w) > 5:
        out += [w[:-3] + "y"]
    elif w.endswith("es") and len(w) > 5:
        out += [w[:-2], w[:-1]]
    elif w.endswith("s") and not w.endswith("ss"):
        out += [w[:-1]]
    return [x for x in out if len(x) >= 4]


_CODE_NAMES: dict[str, dict[str, int]] = {}


def code_names(path: str) -> dict[str, int]:
    """How often each name occurs in a file's code - not in strings, docstrings or comments.
    Names are also split at '_' so 'underscores' matches convert_underscores."""
    if path in _CODE_NAMES:
        return _CODE_NAMES[path]
    import io
    import tokenize
    counts: dict[str, int] = {}
    try:
        src = open(os.path.join(ROOT, path), encoding="utf-8", errors="replace").read()
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.NAME:
                counts[tok.string] = counts.get(tok.string, 0) + 1
                for part in tok.string.split("_"):
                    if part and part != tok.string:
                        counts[part] = counts.get(part, 0) + 1
    except Exception:
        counts = {}
    _CODE_NAMES[path] = counts
    return counts


def definitions(ident: str) -> list[tuple[str, int, str]]:
    pat = r"^[[:space:]]*(async[[:space:]]+)?(def|class)[[:space:]]+" + ident + r"([^A-Za-z0-9_]|$)"
    return parse_grep(git("grep", "-n", "-E", "-e", pat, "--", "*.py"))


def conventions(top: str) -> list[str]:
    """The package's own exception and warning classes, and how the code issues a warning."""
    pkg = top.split("/")[0] if not top.startswith("src/") else "/".join(top.split("/")[:2])
    classes: list[str] = []
    where: dict[str, int] = {}
    pat = r"^class [A-Za-z_][A-Za-z0-9_]*\(.*(Error|Exception|Warning)[A-Za-z0-9_.]*[,)]"
    for f, _, txt in parse_grep(git("grep", "-n", "-E", "-e", pat, "--", pkg + "/*.py")):
        if is_test(f):
            continue
        name = txt.split("(")[0].split()[-1]
        if name not in classes:
            classes.append(name)
            where[f] = where.get(f, 0) + 1
    out: list[str] = []
    if classes:
        home = max(where, key=lambda f: where[f])
        out.append("CONVENTIONS: this package defines its own errors and warnings - raise and warn "
                   "with these, not the builtins, when one fits (mostly in %s):" % home)
        out.append("  " + ", ".join(classes[:14]) + (" ..." if len(classes) > 14 else ""))
    seen = set()
    for f, n, txt in parse_grep(git("grep", "-n", "-E", "-e", r"category=[A-Za-z_.]*Warning|warnings\.warn\(.*Warning",
                                    "--", pkg + "/*.py")):
        key = re.sub(r"\s+", " ", txt.strip())[:90]
        if is_test(f) or key in seen or re.search(r"ignore|filterwarnings|simplefilter|catch_warnings", txt):
            continue
        seen.add(key)
        out.append("  how it warns: %s:%d  %s" % (f, n, key))
        if len(seen) == 2:
            break
    # How it deprecates: a decorator keeps the class's __init__ signature and the function's
    # parameters intact (fastapi_14964: an __init__(*args, **kwargs) override broke the openapi
    # code that reads response_class.__init__'s defaults; the gold used the repo's @deprecated).
    deco = [(f, n) for f, n, txt in parse_grep(git("grep", "-n", "-E", "-e",
                                                   r"^[[:space:]]*@[A-Za-z_.]*deprecated\(",
                                                   "--", pkg + "/*.py"))
            if not is_test(f)]
    if deco:
        src = ""
        imp = parse_grep(git("grep", "-n", "-E", "-e",
                             r"^from (typing_extensions|warnings|deprecated) import .*deprecated",
                             "--", pkg + "/*.py"))
        if imp:
            src = " (" + imp[0][2].strip().split(" import")[0] + ")"
        out.append("  how it deprecates: the @deprecated(\"message\", category=...) decorator%s on the "
                   "class or function, not a warning inside __init__ - e.g. %s"
                   % (src, ", ".join("%s:%d" % fn for fn in deco[:2])))
    if out and not out[0].startswith("CONVENTIONS"):
        out.insert(0, "CONVENTIONS: how this package warns and deprecates - copy it:")
    return out


def module_name(path: str) -> str:
    mod = path[:-3] if path.endswith(".py") else path
    if mod.endswith("/__init__"):
        mod = mod[: -len("/__init__")]
    if mod.startswith("src/"):
        mod = mod[4:]
    return mod.replace("/", ".")


def densest_region(lines: dict[int, int], span: int = 40) -> tuple[int, int]:
    """Window of `span` lines with the highest total weight."""
    keys = sorted(lines)
    best, best_w, j, w = (keys[0], keys[0]), -1, 0, 0
    for i, start in enumerate(keys):
        while j < len(keys) and keys[j] < start + span:
            w += lines[keys[j]]
            j += 1
        if w > best_w:
            best_w, best = w, (start, keys[j - 1])
        w -= lines[start]
    a, b = best
    return max(1, a - 3), b + 3


def blame_summary(path: str, a: int, b: int) -> list[str]:
    out = git("blame", "--line-porcelain", "-L", "%d,%d" % (a, b), "--", path, timeout=30)
    commits: dict[str, dict] = {}
    cur = None
    for line in out.splitlines():
        m = re.match(r"^([0-9a-f]{40}) ", line)
        if m:
            cur = m.group(1)
            commits.setdefault(cur, {"lines": 0, "time": 0, "summary": ""})["lines"] += 1
        elif cur and line.startswith("author-time "):
            commits[cur]["time"] = int(line.split()[1])
        elif cur and line.startswith("summary "):
            commits[cur]["summary"] = line[8:]
    if not commits:
        return ["  (no blame output)"]
    if len(commits) == 1:
        return ["  one commit wrote the whole region - no useful history"]
    note = ("  The commit that wrote the region states the intent your fix must preserve - "
            "it matters most on a regression or an off-by-one.")

    def fmt(label: str, sha: str) -> str:
        c = commits[sha]
        day = time.strftime("%Y-%m-%d", time.gmtime(c["time"])) if c["time"] else "?"
        return "  %-7s %s %s %3d lines  %s" % (label, sha[:8], day, c["lines"], c["summary"][:80])

    newest = max(commits, key=lambda s: commits[s]["time"])
    most = max(commits, key=lambda s: commits[s]["lines"])
    rows = [fmt("newest", newest)]
    if most != newest:
        rows.append(fmt("most", most))
    return rows + [note]


QUOTES = "\"'`"


def _unwrap(piece: str) -> str:
    """Strip whitespace, stray > and <, and outer quotes that enclose the whole value."""
    prev = None
    while piece != prev:
        prev = piece
        piece = piece.strip().lstrip(">").rstrip("<").strip()
        if len(piece) >= 2 and piece[0] == piece[-1] and piece[0] in QUOTES \
                and piece[0] not in piece[1:-1]:
            piece = piece[1:-1]
    return piece


def clean_argv(argv: list[str]) -> list[str]:
    """Split values packed into one argument and strip stray quotes.

    The model's tool-call parser leaves JSON quotes inside list elements: '"--literal"',
    '--literal"' (unmatched - argparse rejected it and locate printed only its usage, k29 smoke
    fastapi_14964), '"ORJSONResponse"' after --literal, '--literal", "pydantic.v1"' (two in one).
    """
    out: list[str] = []
    argv = list(argv)
    i = 0
    while i < len(argv):
        tok = argv[i]
        i += 1
        if out and out[-1] == "--literal":
            # A quoted message the parser split at its commas: '`netrc entry without a username',
            # 'account', 'or password entry`' (k31 smoke requests_7205 - the literal search found
            # nothing). Join the pieces back with ', ' up to the one that closes the quote.
            q = tok.strip()[:1]
            if q in QUOTES and q and not tok.strip().endswith(q) or tok.strip() == q:
                parts = [tok]
                j = i
                while j < len(argv) and not argv[j].strip().endswith(q):
                    j += 1
                if j < len(argv) and q not in "".join(argv[i:j]):
                    parts += argv[i:j + 1]
                    i = j + 1
                    tok = ", ".join(p.strip() for p in parts)
            # A message keeps its inner quotes; only quotes around the whole value go.
            value = _unwrap(tok)
            # ...and a lone quote at one end that nothing closes: '"unclosed message'.
            for end in (0, -1):
                if value and value[end] in QUOTES and value.count(value[end]) == 1:
                    value = value[1:] if end == 0 else value[:-1]
            if any(c.isalnum() for c in value):
                out.append(value)
            continue
        pieces = re.split(r"[\"'`]\s*,\s*[\"'`]", tok)
        for piece in pieces:
            piece = _unwrap(piece)
            if len(pieces) > 1:
                piece = _unwrap(piece.strip(QUOTES))
            if piece.strip(QUOTES).strip() in ("--literal", "--ref"):
                piece = piece.strip(QUOTES).strip()
            if piece in ("--literal", "--ref") or any(c.isalnum() for c in piece):
                out.append(piece)
    return out


REF_TOKEN = re.compile(r"^#(\d{2,6})$|^\S*/(?:pull|issues)/(\d{2,6})(?:[/#?]\S*)?$")


def split_refs(argv: list[str]) -> list[str]:
    """Turn #1234 and PR or issue links into --ref 1234."""
    out = []
    for i, tok in enumerate(argv):
        m = REF_TOKEN.match(tok)
        if m and not (i and argv[i - 1] == "--literal"):
            out += ["--ref", m.group(1) or m.group(2)]
        else:
            out.append(tok)
    return out


def referenced_commits(num: str) -> list[str]:
    found = git("log", "--format=%H", "-F", "--grep=(#%s)" % num, "--grep=pull request #%s " % num)
    return found.split()[:2]


def describe_ref(num: str) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """What a referenced PR changed: (output lines, source file -> function contexts, test files)."""
    commits = referenced_commits(num)
    if not commits:
        return (["REFERENCED #%s: not in this repo's history (an issue, a discussion, or the fix "
                 "being asked for)" % num], {}, [])
    lines, sources, tests = ["(a PR the issue cites wrote the code it is about: its files and "
                             "functions below are ranked first)"], {}, []
    for c in commits:
        lines.append("REFERENCED #%s -> %s" % (num, git("show", "-s", "--date=short",
                                                         "--format=%h %ad %s", c).strip()[:110]))
        for row in git("show", "--numstat", "--format=", c).splitlines():
            parts = row.split("\t")
            if len(parts) != 3 or not parts[2].endswith(".py"):
                continue
            added, deleted, path = parts
            if is_test(path):
                tests.append(path)
                continue
            hunks = git("show", "-U0", "--format=", c, "--", path)
            ctx = []
            for m in re.finditer(r"^@@ [^@]* @@ ?(.*)$", hunks, re.M):
                if m.group(1).strip() and m.group(1).strip() not in ctx:
                    ctx.append(m.group(1).strip())
            sources[path] = ctx
            gone = "" if os.path.exists(os.path.join(ROOT, path)) else "  (no longer exists)"
            where = ("  in: " + " | ".join(x[:60] for x in ctx[:2])) if ctx else ""
            lines.append("  %s (+%s -%s)%s%s" % (path, added, deleted, where, gone))
        if tests:
            lines.append("  tests it wrote: " + ", ".join(sorted(set(tests))[:3]))
    return lines, sources, sorted(set(tests))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--literal", action="append", default=[])
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("idents", nargs="*")
    try:
        # intermixed: identifiers between and after --literal flags (k13 fastapi_14262 failed)
        a = ap.parse_intermixed_args(split_refs(clean_argv(sys.argv[1:])))
    except SystemExit:
        print("locate: bad arguments.\n" + USAGE)
        return 0

    if not os.path.isdir(os.path.join(ROOT, ".git")):
        print("locate: %s is not a git repository\n%s" % (ROOT, BY_HAND))
        return 0
    if not a.literal and not a.idents and not a.ref:
        print("locate: no arguments.\n" + USAGE)
        return 0

    out: list[str] = []
    score: dict[str, float] = {}
    why: dict[str, list[str]] = {}
    marks: dict[str, dict[int, int]] = {}
    ref_tests: dict[str, str] = {}

    def bump(f: str, pts: float, reason: str | None = None) -> None:
        score[f] = score.get(f, 0) + pts
        if reason:
            why.setdefault(f, []).append(reason)

    def mark(f: str, line: int, weight: float) -> None:
        d = marks.setdefault(f, {})
        d[line] = d.get(line, 0) + weight

    for num in dict.fromkeys(a.ref):
        lines, sources, tests = describe_ref(num)
        out.extend(lines)
        weight = 40.0 if len(sources) <= 3 else 20.0
        for f, ctx in sources.items():
            if not os.path.exists(os.path.join(ROOT, f)):
                continue
            bump(f, weight, "ref #%s" % num)
            for c in ctx[:3]:
                for _, n, _ in parse_grep(git("grep", "-n", "-F", "-e", c, "--", f))[:1]:
                    mark(f, n, 20)
        for t in tests:
            if os.path.exists(os.path.join(ROOT, t)):
                ref_tests[t] = num

    for lit in a.literal:
        hits, how = grep_literal(lit)
        src = [h for h in hits if not is_test(h[0])]
        tst = [h for h in hits if is_test(h[0])]
        out.append("LITERAL %r: %d source / %d test hits (%s)" % (lit[:60], len(src), len(tst), how))
        for f, n, txt in (src + tst)[:6]:
            out.append("  %s:%d  %s" % (f, n, txt[:100]))
        for f, n, _ in src:
            bump(f, 40 if how == "exact" else 25, "literal")
            mark(f, n, 20)

    idents = split_idents(a.idents, a.literal)
    weight_of = {i: 1.0 for i in idents}
    if os.environ.get("LOC_STEM"):
        for i in list(idents):
            for v in stems(i):
                if v not in weight_of:
                    weight_of[v] = 0.7
                    idents.append(v)
    use_code = bool(os.environ.get("LOC_CODE"))
    n_files = max(1, len(git("ls-files", "--", "*.py").splitlines()))
    defs_by_file: dict[str, list[str]] = {}
    idf: dict[str, float] = {}
    for ident in idents:
        counts = count_word(ident)
        if not counts:
            continue
        idf[ident] = (math.log((n_files + 1.0) / (len(counts) + 1.0)) + 0.1) * weight_of[ident]
        for f, c in counts.items():
            factor = 1.0
            if use_code and not is_test(f):
                cc = code_names(f).get(ident, 0)
                if cc == 0:
                    factor = float(os.environ.get("LOC_CODE", "0.3"))
                c = max(cc, 1) if cc else c
            bump(f, factor * idf[ident] * (1.0 + 0.3 * math.log(1.0 + c)))
            why.setdefault(f, []).append("%s x%d" % (ident, c))
        for f, n, _ in definitions(ident):
            bump(f, 3.0 * idf[ident])
            defs_by_file.setdefault(f, []).append("%s:%d" % (ident, n))
            mark(f, n, 3.0 * idf[ident])

    for f in list(score):
        if NON_LIBRARY.search(f) and not is_test(f):
            score[f] *= 0.3

    sources = sorted((f for f in score if not is_test(f)), key=lambda f: -score[f])[:3]
    if not sources:
        out.append("NO SOURCE FILE matched. Try other identifiers, or a fragment of the message.")
        out.append(BY_HAND)
        print("\n".join(out)[:MAX_OUT])
        return 0

    out.append("TOP SOURCE FILES (score, matched vocabulary)")
    for i, f in enumerate(sources, 1):
        reasons = ", ".join(r for r in why.get(f, []) if r != "literal")[:90]
        lit = " +literal" if "literal" in why.get(f, []) else ""
        defs = ("  defines " + ", ".join(defs_by_file[f][:4])) if f in defs_by_file else ""
        out.append("  %d. %s  %.0f%s  [%s]%s" % (i, f, score[f], lit, reasons, defs))

    top = sources[0]
    for ident, w in idf.items():
        for _, n, _ in parse_grep(git("grep", "-n", "-w", "-F", "-e", ident, "--", top)):
            mark(top, n, w)
    if marks.get(top):
        a_line, b_line = densest_region(marks[top])
        out.append("BEST REGION %s:%d-%d   read: sed -n '%d,%dp' %s" % (top, a_line, b_line, a_line, b_line, top))
        out.append("HISTORY of that region (git blame)")
        out.extend(blame_summary(top, a_line, b_line))

    recent = git("log", "-3", "--date=short", "--format=  %h %ad %s", "--", top).rstrip()
    if recent:
        out.append("RECENT COMMITS to %s" % top)
        out.extend(line[:110] for line in recent.splitlines())

    mod = module_name(top)
    stem = top.rsplit("/", 1)[-1][:-3]
    importers = set()
    for line in git("grep", "-l", "-F", "-e", mod, "--", "*.py").splitlines():
        if is_test(line):
            importers.add(line)
    tscore: dict[str, float] = {}
    treason: dict[str, list[str]] = {}
    for f in score:
        if is_test(f) and not f.endswith("conftest.py"):
            n_idents = sum(1 for r in why.get(f, []) if " x" in r)
            tscore[f] = n_idents * 10.0
            treason[f] = ["%d idents" % n_idents]
    for f in importers:
        tscore[f] = tscore.get(f, 0) + 30
        treason.setdefault(f, []).insert(0, "imports %s" % mod)
    for f, num in ref_tests.items():
        tscore[f] = tscore.get(f, 0) + 40
        treason.setdefault(f, []).insert(0, "written by #%s" % num)
    for f in list(tscore):
        if stem != "__init__" and stem in f.rsplit("/", 1)[-1]:
            tscore[f] += 10
            treason[f].append("name")
    tests = sorted(tscore, key=lambda f: -tscore[f])[:3]
    if tests:
        out.append("RELATED TEST FILES")
        for f in tests:
            out.append("  %s  (%s)" % (f, ", ".join(treason[f])))
        out.append("After your edit: baseline.py %s" % tests[0])
    else:
        out.append("RELATED TEST FILES: none found - the hidden test may be a new file")

    conv = conventions(top)
    room = MAX_OUT - len(NEXT) - 20 - (len("\n".join(conv)) + 1 if conv else 0)
    text = "\n".join(out)
    if len(text) > room:
        text = text[:room] + "\n[... cut]"
    if conv:
        text += "\n" + "\n".join(conv)
    print(text + "\n" + NEXT)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("locate failed (%s: %s).\n%s" % (type(exc).__name__, exc, BY_HAND))
        sys.exit(0)
