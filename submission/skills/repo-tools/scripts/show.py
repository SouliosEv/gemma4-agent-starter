"""Show several pieces of code, tests or search results in ONE call.

Usage (k21): installed to /tmp/rt by install.py, then run with run_command:
    python /tmp/rt/show.py "pkg/mod.py:120-160" "tests/test_mod.py:30-70" "grep:exact text"
Also accepted, as run_skill_script args (an object; the keys only set the order):
    {"1": "pkg/mod.py:120-160", "2": "tests/test_mod.py:30-70", "3": "grep:exact text"}
which arrives as --1 ITEM --2 ITEM ...  The older list form ITEM [ITEM ...] also works.
At most 6 items:

    path/to/file.py:120-160   those lines, numbered
    path/to/file.py:120       lines 120-159
    path/to/file.py           the first 60 lines
    grep:TEXT                 where TEXT occurs in the .py files (exact text, at most 20 hits)
    NAME  (or def:NAME)       where the function or class NAME is defined, with its whole body
                              (grep:def NAME does the same)

Everything shares one output of about 4800 characters, split fairly: a short item leaves its
unused space to the others, and an item that does not fit says which lines were cut, so nothing
disappears silently. Always exits 0, so a search that finds nothing never turns the call into an
error.

Runs inside the task sandbox from a temporary directory, so every path is resolved against
/workspace (see _find_root; SKILL_ROOT overrides it for testing).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys


def _find_root():
    """/workspace in the scorer's container. The local subprocess sandbox has no /workspace and
    rewrites the path only in command strings, but starts every command in the real workspace,
    and bash exports that directory as PWD before the wrapper moves to a temp dir."""
    for cand in (os.environ.get("SKILL_ROOT"), "/workspace", os.environ.get("PWD")):
        if cand and os.path.isdir(os.path.join(cand, ".git")):
            return cand
    return os.environ.get("SKILL_ROOT") or "/workspace"


ROOT = _find_root()
TOTAL = 4850          # the harness keeps 5000 characters of a call's output
MAX_ITEMS = 6
MAX_LINES = 150       # per range; a bigger request is clamped and says so
DEFAULT_SPAN = 40
LINE_WIDTH = 200
GREP_HITS = 20
QUOTES = "\"'`"
USAGE = ('show.py: give up to 6 items, e.g. python /tmp/rt/show.py "pkg/mod.py:120-160" '
         '"function_name" "grep:exact text"')
RANGE = re.compile(r"^(?P<path>.+?)(?:[:\s]+L?(?P<a>\d+)(?:\s*[-:,]\s*L?(?P<b>\d+))?)?$")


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


def git(*args: str) -> tuple[int, str]:
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        return r.returncode, r.stdout
    except Exception:
        return 1, ""


def clean(tok: str) -> str:
    tok = tok.strip()
    while len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in QUOTES:
        tok = tok[1:-1].strip()
    return tok


def resolve(path: str) -> str | None:
    path = path.strip().strip(QUOTES)
    if path.startswith("/workspace/"):
        path = path[len("/workspace/"):]
    while path.startswith("./"):
        path = path[2:]
    full = os.path.realpath(os.path.join(ROOT, path))
    root = os.path.realpath(ROOT)
    if full != root and not full.startswith(root + os.sep):
        return None
    return full if os.path.isfile(full) else None


def range_item(tok: str) -> dict:
    m = RANGE.match(tok)
    path, a, b = (m.group("path"), m.group("a"), m.group("b")) if m else (tok, None, None)
    full = resolve(path)
    if full is None:
        return {"head": "== %s: no such file" % path, "lines": [], "note": ""}
    with open(full, encoding="utf-8", errors="replace") as fh:
        text = fh.read().splitlines()
    n = len(text)
    a = int(a) if a else 1
    b = int(b) if b else (a + DEFAULT_SPAN - 1 if m and m.group("a") else min(n, 60))
    if b < a:
        a, b = b, a
    note = ""
    if b - a + 1 > MAX_LINES:
        b = a + MAX_LINES - 1
        note = "asked for more than %d lines; showing %d-%d" % (MAX_LINES, a, b)
    a, b = max(1, a), min(n, b)
    if a > n:
        return {"head": "== %s: has only %d lines" % (path, n), "lines": [], "note": ""}
    lines = ["%6d  %s" % (i, text[i - 1][:LINE_WIDTH]) for i in range(a, b + 1)]
    rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
    return {"head": "== %s:%d-%d (of %d lines)" % (rel, a, b, n), "lines": lines, "note": note,
            "first": a}


def grep_item(text: str) -> dict:
    if not text:
        return {"head": "== grep: empty search text", "lines": [], "note": ""}
    how = "exact"
    _, out = git("grep", "-n", "-I", "-F", "-e", text, "--", "*.py")
    hits = out.splitlines()
    if not hits:
        how = "case-insensitive"
        _, out = git("grep", "-n", "-I", "-i", "-F", "-e", text, "--", "*.py")
        hits = out.splitlines()
    if not hits:
        return {"head": "== grep %r: no match in any .py file" % text, "lines": [], "note": ""}
    shown = [h[:LINE_WIDTH] for h in hits[:GREP_HITS]]
    note = ("%d more hits not shown; search a longer text" % (len(hits) - GREP_HITS)
            if len(hits) > GREP_HITS else "")
    return {"head": "== grep %r: %d hits (%s)" % (text, len(hits), how), "lines": shown,
            "note": note, "grep": True}


DEF_LINES = 80
IDENT = re.compile(r"^[A-Za-z_][\w.]*$")
DEF_GREP = re.compile(r"^(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)\s*$")


def def_items(name: str) -> list[dict]:
    """Where NAME is defined (def or class), each hit with its whole body - one call instead of
    `grep -n "def NAME"` followed by a range read, the commonest pair in our traces (342 times
    in 103 of 227 task runs). Source hits come before test hits; at most two are shown."""
    name = name.split(".")[-1]
    if not re.match(r"^[A-Za-z_]\w*$", name):
        return [{"head": "== def %r: not a name" % name, "lines": [], "note": ""}]
    pat = r"^[[:space:]]*(async[[:space:]]+)?(def|class)[[:space:]]+%s[[:space:]]*[(:\[]" % name
    _, out = git("grep", "-n", "-I", "-E", "-e", pat, "--", "*.py")
    hits = []
    for h in out.splitlines():
        parts = h.split(":", 2)
        if len(parts) == 3 and parts[1].isdigit():
            hits.append((parts[0], int(parts[1])))
    if not hits:
        return [{"head": "== def %s: no def or class of that name in any .py file (try grep:%s)"
                 % (name, name), "lines": [], "note": ""}]
    hits.sort(key=lambda h: (bool(TEST_PATH.search(h[0])), h[0], h[1]))
    items = []
    for path, start in hits[:2]:
        full = resolve(path)
        if full is None:
            continue
        with open(full, encoding="utf-8", errors="replace") as fh:
            text = fh.read().splitlines()
        indent = len(text[start - 1]) - len(text[start - 1].lstrip())
        end = start
        for i in range(start, len(text)):          # text[i] is line i + 1
            line = text[i]
            if line.strip() and len(line) - len(line.lstrip()) <= indent \
                    and not line.lstrip().startswith((")", "]", "}")):
                break
            end = i + 1
        while end > start and not text[end - 1].strip():
            end -= 1
        note = ""
        if end - start + 1 > DEF_LINES:
            note = ("the definition runs to line %d; ask for %s:%d-%d for the rest"
                    % (end, path, start + DEF_LINES, end))
            end = start + DEF_LINES - 1
        lines = ["%6d  %s" % (i, text[i - 1][:LINE_WIDTH]) for i in range(start, end + 1)]
        items.append({"head": "== def %s -> %s:%d-%d (of %d lines)" % (name, path, start, end,
                                                                      len(text)),
                      "lines": lines, "note": note, "first": start})
    if len(hits) > 2:
        items[-1]["note"] = ((items[-1]["note"] + "; ") if items[-1]["note"] else "") + \
            "also defined at " + ", ".join("%s:%d" % h for h in hits[2:6])
    return items


def render(items: list[dict]) -> str:
    """Fair share of TOTAL: items are filled smallest first, each taking at most an equal share
    of what is left, so a short item never starves a long one and nothing is cut silently.
    Notes take room only where something was cut; the result is then trimmed to TOTAL exactly,
    always from the item that still shows the most lines."""
    def size(it, k):
        return len(it["head"]) + 1 + sum(len(x) + 1 for x in it["lines"][:k])

    # Fair share beat "a floor each, the rest in the order asked" on the 127 public tasks:
    # the same gold coverage (90/127) and the neighbouring test shown whole in 105 vs 95.
    keep = {}
    left = TOTAL
    order = sorted(range(len(items)), key=lambda i: size(items[i], len(items[i]["lines"])))
    for pos, i in enumerate(order):
        share = left // (len(order) - pos)
        it = items[i]
        k = len(it["lines"])
        while k > 0 and size(it, k) > share:
            k -= 1
        keep[i] = k
        left -= size(it, k)
    text = assemble(items, keep)
    while len(text) > TOTAL and any(keep.values()):
        i = max(keep, key=lambda j: keep[j])
        keep[i] -= 1
        text = assemble(items, keep)
    return text


def assemble(items: list[dict], keep: dict) -> str:
    out = []
    for i, it in enumerate(items):
        out.append(it["head"])
        out.extend(it["lines"][:keep[i]])
        if it.get("note"):
            out.append("   (%s)" % it["note"])
        cut = len(it["lines"]) - keep[i]
        if cut > 0:
            if it.get("grep"):
                out.append("   (%d hits cut to fit the output)" % cut)
            else:
                first = it["first"] + keep[i]
                last = it["first"] + len(it["lines"]) - 1
                out.append("   (lines %d-%d cut to fit the output - ask for them separately)"
                           % (first, last))
    return "\n".join(out)


def object_argv(argv: list[str]) -> list[str]:
    """Arguments passed as an object arrive as '--key value' pairs (ADK's run_skill_script).
    The object form is what the prompt asks for: vLLM 0.19.1's Gemma 4 parser can loop forever
    on an ARRAY element that contains ']' and lacks the <|"|> string delimiters, freezing the
    whole server - and code ranges and searches often contain brackets. Every value is one item;
    a value holding several lines or ';'-separated ranges is split (not grep:, whose text may
    contain ';'). The old list form passes through unchanged."""
    out, i = [], 0
    while i < len(argv):
        if re.match(r"^--[A-Za-z0-9_][\w-]*$", argv[i]) and i + 1 < len(argv):
            val = argv[i + 1].strip()
            i += 2
            if val.startswith("[") and val.endswith("]"):   # a list written as one string
                val = val[1:-1]
            parts = val.splitlines()
            if not clean(val).lower().startswith("grep:"):
                parts = [p for line in parts for p in line.split(";")]
            out.extend(p for p in (clean(x) for x in parts) if p)
            continue
        out.append(argv[i])
        i += 1
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    args = [clean(a) for a in object_argv(sys.argv[1:])]
    # The model sometimes packs a list into one string: '"a.py:1-9", "b.py:3-7"'.
    toks = []
    for a in args:
        toks.extend(clean(p) for p in re.split(r"[\"'`]\s*,\s*[\"'`]", a) if clean(p))
    if not toks:
        print(USAGE)
        return 0
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        print("show: %s is not a git repository" % ROOT)
        return 0
    extra = ""
    if len(toks) > MAX_ITEMS:
        extra = "(only the first %d of %d items shown)" % (MAX_ITEMS, len(toks))
        toks = toks[:MAX_ITEMS]
    global TOTAL
    note, refuse = lookup_note()
    if refuse:
        print(note)
        return 0
    if note:
        TOTAL -= len(note) + 1
    items = []
    for tok in toks:
        if tok.lower().startswith("grep:"):
            text = clean(tok[5:])
            m = DEF_GREP.match(text)        # grep:def name  -> the definition itself
            items.extend(def_items(m.group(1)) if m else [grep_item(text)])
        elif tok.lower().startswith("def:"):
            items.extend(def_items(clean(tok[4:])))
        elif IDENT.match(tok) and resolve(tok) is None and not tok.endswith(".py"):
            items.extend(def_items(tok))    # a bare name: where it is defined, with its body
        else:
            items.append(range_item(tok))
    items = items[:MAX_ITEMS]
    text = render(items)
    print((note + "\n" if note else "") + text + ("\n" + extra if extra else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
