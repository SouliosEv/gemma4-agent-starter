"""Locate the code an issue is about, in one call.

Usage:
    locate.py [--literal TEXT ...] IDENT [IDENT ...]

    --literal TEXT  an exact string from the issue, usually an error message (repeatable)
    IDENT           identifiers and distinctive words from the issue

Prints, in at most a few thousand characters:
    - where each literal occurs (falling back to its longest fragment, because issues
      quote rendered messages while the source holds the format string)
    - the source files ranked by how much of the issue's vocabulary they contain
    - where the identifiers are defined
    - the densest region of the top file, and its git blame history
    - the test files most related to the top file, by what they import and mention

Runs inside the task sandbox from a temporary directory, so every path is resolved
against /workspace (see _find_root; SKILL_ROOT overrides it for testing).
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
    """/workspace in the scorer's container. The local subprocess sandbox has no /workspace and
    rewrites the path only in command strings, but starts every command in the real workspace,
    and bash exports that directory as PWD before the wrapper moves to a temp dir."""
    for cand in (os.environ.get("SKILL_ROOT"), "/workspace", os.environ.get("PWD")):
        if cand and os.path.isdir(os.path.join(cand, ".git")):
            return cand
    return os.environ.get("SKILL_ROOT") or "/workspace"


ROOT = _find_root()
MAX_OUT = 3500
MAX_IDENTS = 12

# Demos, benchmarks, generated tables and build scripts mention everything and are rarely
# where a fix goes. docs_src/ is deliberately NOT here: it is the edit target for doc tasks.
NON_LIBRARY = re.compile(
    r"(^|/)(benchmarks?|examples?|demos?|scripts|tools|vendor|third_party|docs)/|(^|/)[^/]*_data/"
    r"|(^|/)(__main__|setup|noxfile|tasks)\.py$"
)

# Identifiers passed explicitly are trusted, minus Python keywords. Words taken from a
# literal are prose, so they also lose common English and generic programming words.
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
            errors="replace", timeout=timeout,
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
    # A rendered message ("Invalid value 5 for 'x'") vs its format string
    # ("Invalid value {v} for {name!r}"): search the longest literal-free pieces.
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
                # Explicit numbers count (status codes, error codes, code points); prose ones don't.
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


def definitions(ident: str) -> list[tuple[str, int, str]]:
    pat = r"^[[:space:]]*(async[[:space:]]+)?(def|class)[[:space:]]+" + ident + r"([^A-Za-z0-9_]|$)"
    return parse_grep(git("grep", "-n", "-E", "-e", pat, "--", "*.py"))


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

    def fmt(label: str, sha: str) -> str:
        c = commits[sha]
        day = time.strftime("%Y-%m-%d", time.gmtime(c["time"])) if c["time"] else "?"
        return "  %-7s %s %s %3d lines  %s" % (label, sha[:8], day, c["lines"], c["summary"][:80])

    newest = max(commits, key=lambda s: commits[s]["time"])
    most = max(commits, key=lambda s: commits[s]["lines"])
    rows = [fmt("newest", newest)]
    if most != newest:
        rows.append(fmt("most", most))
    return rows


QUOTES = "\"'`"


def clean_argv(argv: list[str]) -> list[str]:
    """The model sometimes packs several values into one string or keeps the quotes of the
    example call: '--literal", "msg' or '"markup"' or '">"'. Split those and strip the quotes."""
    out = []
    for tok in argv:
        pieces = re.split(r"[\"'`]\s*,\s*[\"'`]", tok)
        for piece in pieces:
            piece = piece.strip()
            while len(piece) >= 2 and piece[0] == piece[-1] and piece[0] in QUOTES:
                piece = piece[1:-1].strip()
            if len(pieces) > 1:
                piece = piece.strip(QUOTES).strip()
            piece = piece.lstrip(">").rstrip("<").strip()
            if any(c.isalnum() for c in piece):
                out.append(piece)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--literal", action="append", default=[])
    ap.add_argument("idents", nargs="*")
    a = ap.parse_args(clean_argv(sys.argv[1:]))

    if not os.path.isdir(os.path.join(ROOT, ".git")):
        print("locate: %s is not a git repository" % ROOT)
        return 0
    if not a.literal and not a.idents:
        print("locate: give at least one --literal or identifier")
        return 0

    out: list[str] = []
    score: dict[str, float] = {}
    why: dict[str, list[str]] = {}
    marks: dict[str, dict[int, int]] = {}

    def bump(f: str, pts: float, reason: str | None = None) -> None:
        score[f] = score.get(f, 0) + pts
        if reason:
            why.setdefault(f, []).append(reason)

    def mark(f: str, line: int, weight: float) -> None:
        d = marks.setdefault(f, {})
        d[line] = d.get(line, 0) + weight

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
    n_files = max(1, len(git("ls-files", "--", "*.py").splitlines()))
    defs_by_file: dict[str, list[str]] = {}
    idf: dict[str, float] = {}
    for ident in idents:
        counts = count_word(ident)
        if not counts:
            continue
        # A word found in 200 files says little about which one is wrong; one found in 3 says a lot.
        idf[ident] = math.log((n_files + 1.0) / (len(counts) + 1.0)) + 0.1
        for f, c in counts.items():
            bump(f, idf[ident] * (1.0 + 0.3 * math.log(1.0 + c)))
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
        print("\n".join(out)[:MAX_OUT])
        return 0

    out.append("TOP SOURCE FILES (score, matched vocabulary)")
    for i, f in enumerate(sources, 1):
        reasons = ", ".join(r for r in why.get(f, []) if r != "literal")[:90]
        lit = " +literal" if "literal" in why.get(f, []) else ""
        defs = ("  defines " + ", ".join(defs_by_file[f][:4])) if f in defs_by_file else ""
        out.append("  %d. %s  %.0f%s  [%s]%s" % (i, f, score[f], lit, reasons, defs))

    top = sources[0]
    # Weight each mention by its word's rarity, so the region lands where the rare words are.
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

    # Related tests: import the top module, mention the vocabulary, or share its name.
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
    for f in list(tscore):
        if stem != "__init__" and stem in f.rsplit("/", 1)[-1]:
            tscore[f] += 10
            treason[f].append("name")
    tests = sorted(tscore, key=lambda f: -tscore[f])[:3]
    if tests:
        out.append("RELATED TEST FILES")
        for f in tests:
            out.append("  %s  (%s)" % (f, ", ".join(treason[f])))
        out.append("NEXT: read the region, then baseline.py %s" % tests[0])
    else:
        out.append("RELATED TEST FILES: none found - the hidden test may be a new file")

    text = "\n".join(out)
    print(text if len(text) <= MAX_OUT else text[:MAX_OUT] + "\n[... cut]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
