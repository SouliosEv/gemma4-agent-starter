"""Locate the code an issue is about, in one call.

Usage (k21): installed to /tmp/rt by install.py, then run with run_command:
    python /tmp/rt/locate.py --literal "exact message" "IdentA" "IdentB" "#1234"
Also accepted, as run_skill_script args (an object):
    {"literal": "exact message", "literal2": "another message", "words": "IdentA IdentB #1234"}
which arrives as: --literal TEXT [--literal2 TEXT ...] --words "IDENT IDENT ..."
The list form also works: --literal TEXT ... IDENT [IDENT ...]

    literal   an exact string from the issue, usually an error message
    words     identifiers, distinctive words, #numbers and PR/issue links from the issue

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
MAX_OUT = 3500        # everything except the region's code
TOTAL = 4800          # with the code; the harness keeps 5000 characters of a call's output
CODE_LINES = 60
LINE_WIDTH = 160
MAX_IDENTS = 12


# --- edit nudge (k21). The model reads in small slices until the budget is gone (rich_3470:
# 30+ look-ups, the edit came after its own submit_patch), and prompt rules about pacing have
# never changed that; tool output does. So locate.py and show.py count this task's look-ups,
# and from the NUDGE_AT-th on, while no source file is edited, say so at the top of the output.
NUDGE_AT = 6
BLOCK_AT = 10
# The local sandbox rewrites /tmp only in command strings and points TMPDIR at the place it
# maps it to; a Docker sandbox leaves TMPDIR unset and uses /tmp itself.
TMP = (os.environ.get("TMPDIR") or "/tmp") if os.name != "nt" else os.environ.get("TEMP", ".")
TEST_PATH = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)")


def _git_out(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              errors="replace", timeout=20).stdout
    except Exception:
        return ""


def lookup_note() -> tuple[str, bool]:
    """Count this call; return (text to print first, refuse this call). Never raises.

    The count lives in TMP, keyed by workspace and HEAD so a later task starts from zero even
    where /tmp is shared between tasks. 'Edited' means any changed or new file outside build/
    that is not a test file. From NUDGE_AT on the output starts with a note; from BLOCK_AT on
    the script shows nothing until a source file is edited (lab try 2: the note alone was
    printed 11 times and ignored, and the cap stopped the edit the model finally wanted)."""
    try:
        import hashlib
        key = hashlib.sha1((ROOT + _git_out("rev-parse", "HEAD").strip()).encode()).hexdigest()[:12]
        path = os.path.join(TMP, "_rt_lookups_%s" % key)
        n = 1
        if os.path.exists(path):
            with open(path) as fh:
                n = int(fh.read().strip() or 0) + 1
        with open(path, "w") as fh:
            fh.write(str(n))
        if n < NUDGE_AT:
            return "", False
        for line in _git_out("status", "--porcelain", "--untracked-files=all").splitlines():
            f = line[3:].strip().strip('"').split(" -> ")[-1]
            if f and not f.startswith("build/") and not TEST_PATH.search(f):
                return "", False
        if n >= BLOCK_AT:
            return ("REFUSED: look-up %d and still no source file edited, so this script shows "
                    "nothing more until you edit one. Make your best-candidate edit now with "
                    "edit_file - a wrong edit can be corrected afterwards, an unedited tree scores "
                    "zero. After any source edit this script works again." % n), True
        return ("NOTE: look-up %d and no source file is edited yet. You have read enough to act: "
                "make your best-candidate edit in your next call, then check it. From look-up %d "
                "this script refuses until a source file is edited." % (n, BLOCK_AT)), False
    except Exception:
        return "", False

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
    for i, tok in enumerate(argv):
        if i and argv[i - 1] == "--literal":
            # A quoted message is data: ('', '' ,'') or {"a": ["b", "c"]} must reach grep intact.
            # But the model also wraps whole list elements in quotes ('"425"', '"HTTPParser"' in
            # the k20 lab): those quotes are not in the issue, and grepping for them found
            # nothing (requests_6592) or the __all__ entry instead of the class (httpx_3672).
            # Strip one wrapping pair unless the same quote also occurs inside, so '', '' stays.
            lit = tok.strip()
            while (len(lit) >= 2 and lit[0] == lit[-1] and lit[0] in QUOTES
                   and lit[0] not in lit[1:-1]):
                lit = lit[1:-1].strip()
            out.append(lit if any(c.isalnum() for c in lit) else tok)
            continue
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


def object_argv(argv: list[str]) -> list[str]:
    """Arguments passed as an object arrive as '--key value' pairs (ADK's run_skill_script:
    args={"literal": "msg", "words": "A B #12"} -> --literal msg --words "A B #12").
    The object form is what the prompt asks for (again since k21): vLLM 0.19.1's Gemma 4 parser
    loops forever on an ARRAY element that contains ']' and lacks the <|"|> string delimiters,
    freezing the whole server, and issue identifiers like Json[list[str]] contain brackets
    (fastapi_14616 froze it in 3 of 4 list-form runs). The list form slips less often, but the
    same backtick slip occurs in both forms. --literal, --literal2..N keep the message intact;
    every other key (words, idents, terms, ref, ...) is split into separate words. The list form
    passes through."""
    out, i = [], 0
    while i < len(argv):
        m = re.match(r"^--([A-Za-z_][\w-]*)$", argv[i])
        if m and i + 1 < len(argv):
            key, val = m.group(1).lower(), argv[i + 1]
            i += 2
            if key.startswith("literal") or key in ("message", "msg", "error"):
                out += ["--literal", val]
            else:
                for w in re.split(r"[\s,;]+", val):
                    w = w.strip("\"'`[](){}<>")
                    if w:
                        out.append("#" + w if key.startswith("ref") and w.isdigit() else w)
            continue
        out.append(argv[i])
        i += 1
    return out


REF_TOKEN = re.compile(r"^#(\d{2,6})$|^\S*/(?:pull|issues)/(\d{2,6})(?:[/#?]\S*)?$")


def split_refs(argv: list[str]) -> list[str]:
    """A whole argument that is '#14297' or a PR/issue link becomes '--ref 14297'. A bare
    number stays an identifier (in 'status code 425' the number is the clue), and so does a
    quoted message that merely contains a link."""
    out = []
    for i, tok in enumerate(argv):
        m = REF_TOKEN.match(tok)
        if m and not (i and argv[i - 1] == "--literal"):
            out += ["--ref", m.group(1) or m.group(2)]
        else:
            out.append(tok)
    return out


def referenced_commits(num: str) -> list[str]:
    # Squash merges end the subject with "(#N)"; merge commits say "Merge pull request #N from".
    found = git("log", "--format=%H", "-F", "--grep=(#%s)" % num, "--grep=pull request #%s " % num)
    return found.split()[:2]


def describe_ref(num: str) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """What a referenced PR changed: (output lines, source file -> function contexts, test files)."""
    commits = referenced_commits(num)
    if not commits:
        return (["REFERENCED #%s: not in this repo's history (an issue, a discussion, or the fix "
                 "being asked for)" % num], {}, [])
    lines, sources, tests = [], {}, []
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
        sys.stdout.reconfigure(errors="replace")   # source files may hold undecodable bytes
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--literal", action="append", default=[])
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("idents", nargs="*")
    try:
        a = ap.parse_args(split_refs(clean_argv(object_argv(sys.argv[1:]))))
    except SystemExit:
        # argparse exits 2 on bad arguments, and the skill wrapper turns a non-zero exit into
        # a tool error with no output, so say what went wrong instead.
        print('locate: bad arguments. Use: python /tmp/rt/locate.py --literal "exact message" "Ident1" "Ident2" "#1234"')
        return 0

    if not os.path.isdir(os.path.join(ROOT, ".git")):
        print("locate: %s is not a git repository" % ROOT)
        return 0
    if not a.literal and not a.idents and not a.ref:
        print("locate: give at least one --literal, --ref or identifier")
        return 0

    note, refuse = lookup_note()
    if refuse:
        print(note)
        return 0
    out: list[str] = [note] if note else []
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

    # A PR the issue cites wrote the code it complains about, so its files and functions lead.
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
    code_at, code_span = None, None
    if marks.get(top):
        a_line, b_line = densest_region(marks[top])
        out.append("BEST REGION %s:%d-%d   (its code is printed below)" % (top, a_line, b_line))
        out.append("HISTORY of that region (git blame)")
        out.extend(blame_summary(top, a_line, b_line))
        code_at, code_span = len(out), (a_line, b_line)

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
    for f, num in ref_tests.items():
        tscore[f] = tscore.get(f, 0) + 40
        treason.setdefault(f, []).insert(0, "written by #%s" % num)
    for f in list(tscore):
        if stem != "__init__" and stem in f.rsplit("/", 1)[-1]:
            tscore[f] += 10
            treason[f].append("name")
    # Ties broken by path (shorter, then alphabetical): `importers` is a set, so without this the
    # same call listed - and recommended - a different test file from run to run.
    tests = sorted(tscore, key=lambda f: (-tscore[f], len(f), f))[:3]
    if tests:
        out.append("RELATED TEST FILES")
        for f in tests:
            out.append("  %s  (%s)" % (f, ", ".join(treason[f])))
        out.append("NEXT: read %s and any other code you need in ONE show.py call" % tests[0])
    else:
        out.append("RELATED TEST FILES: none - no test file covers this code, so the hidden test "
                   "will be a new file. Do not search tests/ for one; check your fix with a few "
                   "asserts in build/check_issue.py")

    text = "\n".join(out)
    max_out = MAX_OUT + (len(note) + 1 if note else 0)
    if len(text) > max_out or code_at is None:
        print(text if len(text) <= max_out else text[:max_out] + "\n[... cut]")
        return 0
    before, after = "\n".join(out[:code_at]), "\n".join(out[code_at:])
    print(before + "\n" + region_code(top, code_span, TOTAL - len(text) - 80) + "\n" + after)
    return 0


def region_code(path: str, span: tuple[int, int], budget: int) -> str:
    """The BEST REGION's code, numbered, within `budget` characters - this is the read the
    agent made next in 44 % of real runs, so it costs no extra call."""
    try:
        with open(os.path.join(ROOT, path), encoding="utf-8", errors="replace") as fh:
            src = fh.read().splitlines()
    except OSError:
        return "CODE: could not read %s" % path
    a, b = span[0], min(span[1], span[0] + CODE_LINES - 1, len(src))
    head = "CODE %s:%d-%d" % (path, a, b)
    lines, used = [head], len(head) + 1
    for i in range(a, b + 1):
        row = "%6d  %s" % (i, src[i - 1][:LINE_WIDTH])
        if used + len(row) + 1 > budget:
            lines.append("   (lines %d-%d cut to fit - show.py %s:%d-%d)" % (i, b, path, i, b))
            break
        lines.append(row)
        used += len(row) + 1
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
