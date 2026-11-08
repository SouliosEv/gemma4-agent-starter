# The lab workbench: one task at a time, every step readable, the prompt or a skill file
# changed between runs. scripts/build_lab_notebook.py places this file as a cell after the eval
# notebook's cells, which there evaluate no task and only define run_arm() and the watchdog.
#
# Usage, each in its own cell:
#   show_issue('rich_3535')                 the issue text the agent sees
#   run_one('rich_3535')                    run it; every tool call prints live
#   show_trace()                            the last run step by step: thinking, call, result
#   show_patch()                            the agent's patch, then the gold patch
#   history()                               every run of this session in one table
#   show_prompt('locate')                   prompt lines containing a word (no word: all)
#   edit_prompt('old text', 'new text')     change the prompt for the next runs
#   edit_agent_file('skills/repo-tools/scripts/show.py', 'old', 'new')
#   use_list_form()                         skill args back to the list form (prompt + SKILL.md)
#   reset_all()                             prompt and skill files back to the built version
#
# The agent is recompiled from /kaggle/working/submission for every task
# (swegemma/harness/agent_runner.py:616), so every edit applies from the next run_one on.
import ast
import itertools
import json
import time

SESSION_DEADLINE_MIN = None   # cell 18's session guard would refuse tasks after 120 min
LIVE = True                   # print every tool call while the task runs
PROMPT = BASE_PROMPT          # what the next run_one uses
SKILL_MD = 'skills/repo-tools/SKILL.md'
WB_ROWS = []
WB_LAST = {'name': None, 'task': None, 'result': None}
_WB_TRY = itertools.count(1)


# --- live view: cell 6 appends every tool call to TOOL_LOG, looked up by name at call time
class _LiveLog(list):
    def append(self, e):
        super().append(e)
        if not LIVE:
            return
        try:
            res = str(e.get('error') or e.get('result') or '')
            print(f"  #{e['call']:>2} {e['tool']:<17}{e['secs']:>6}s  {e['args'][:220]}",
                  flush=True)
            print('        -> ' + res[:300].replace('\n', ' | '), flush=True)
        except Exception:
            pass


TOOL_LOG = _LiveLog(TOOL_LOG)

# --- keep the full result of the last task (run_arm keeps only a summary row): the grader's
# test output is the only place that says WHY a patch failed the hidden tests
from swegemma.evaluate import Evaluator as _WbEvaluator

_wb_orig_eval = getattr(_WbEvaluator, '_wb_orig_eval', None) or _WbEvaluator.evaluate_task


async def _wb_evaluate_task(self, *args, **kwargs):
    result = await _wb_orig_eval(self, *args, **kwargs)
    WB_LAST['result'] = result
    return result


_WbEvaluator._wb_orig_eval = _wb_orig_eval
_WbEvaluator.evaluate_task = _wb_evaluate_task


# --- running
def run_one(task_id, note=''):
    """Run one task with the current PROMPT and skill files, print the outcome."""
    if task_id not in by_id:
        raise KeyError(f'{task_id} is not in tasks.jsonl')
    n = next(_WB_TRY)
    name = f'try{n}_{task_id}'
    arm = dict(ARMS[0], name=name, why=note or 'workbench', prompt=PROMPT)
    WB_LAST.update(name=name, task=task_id, result=None)
    print(f'try {n}: {task_id}  prompt {len(PROMPT)} chars  {note}', flush=True)
    t0 = time.time()
    got = run_arm(arm, [by_id[task_id]])
    if not got:
        print('no result - see the messages above (watchdog, or the task raised)')
        return name
    row = dict(got[0], note=note, prompt_chars=len(PROMPT))
    WB_ROWS.append(row)
    res = WB_LAST['result']
    print('')
    print(f"RESOLVED={row['resolved']}  calls={row['tool_calls']}  {row['duration_s']}s  "
          f"first edit at call {row['first_edit_at']}  patch {row['patch_chars']} chars  "
          f"(wall {time.time() - t0:.0f}s)")
    if row['error']:
        print('error:', row['error'])
    if res is not None and not row['resolved'] and getattr(res, 'test_output', ''):
        print('')
        print('--- hidden tests, last 2500 chars of the grader output ---')
        print(res.test_output[-2500:])
    return name


def history():
    """Every run of this session, oldest first."""
    if not WB_ROWS:
        print('no runs yet')
        return
    print(f"{'run':<26}{'ok':<4}{'calls':>6}{'secs':>7}{'edit@':>7}{'patch':>7}  note")
    for r in WB_ROWS:
        print(f"{r['arm']:<26}{'yes' if r['resolved'] else 'no':<4}{r['tool_calls']:>6}"
              f"{r['duration_s']:>7.0f}{str(r['first_edit_at']):>7}{r['patch_chars']:>7}  "
              f"{r['note']}")


# --- reading
def show_issue(task_id, limit=4000):
    text = by_id[task_id].problem_statement
    print(text[:limit] + ('\n... (%d more chars)' % (len(text) - limit) if len(text) > limit else ''))


def _as_list(x):
    if isinstance(x, str):
        try:
            return ast.literal_eval(x)
        except Exception:
            return [x]
    return x or []


def _obs_text(o):
    if isinstance(o, str):
        try:
            o = ast.literal_eval(o)
        except Exception:
            return o
    if isinstance(o, dict):
        return str(o.get('content', o))
    if isinstance(o, list):
        return ' || '.join(_obs_text(x) for x in o)
    return str(o)


def show_trace(name=None, think=700, obs=500):
    """The run step by step: the end of the model's thinking, the call, the start of the result."""
    name = name or WB_LAST['name']
    files = sorted((RESULTS_ROOT / name).rglob('trace_*.json')) if name else []
    if not files:
        print(f'no trace for {name}')
        return
    trace = json.loads(files[0].read_text(encoding='utf-8'))
    prev = None
    for step in trace.get('steps', []):
        extra = step.get('extra') or {}
        if isinstance(extra, str):
            extra = _as_list(extra) if extra.startswith('{') else {}
        ts = extra.get('timestamp') if isinstance(extra, dict) else None
        dt = f'+{ts - prev:.0f}s' if ts and prev else ''
        prev = ts or prev
        msg = (step.get('message') or '').strip()
        calls = _as_list(step.get('tool_calls'))
        if not calls and not msg:
            continue
        print('=' * 100)
        print(f"step {step.get('step_id')} {step.get('source', '')} {dt}")
        if msg:
            print('  THINK: ' + ('...' if len(msg) > think else '') + msg[-think:].replace('\n', ' '))
        for c in calls:
            if isinstance(c, dict):
                print(f"  CALL:  {c.get('function_name')} {str(c.get('arguments'))[:400]}")
        if step.get('observation'):
            print('  GOT:   ' + _obs_text(step['observation'])[:obs].replace('\n', ' | '))


def show_patch(name=None):
    name = name or WB_LAST['name']
    task = name.split('_', 1)[1] if name else None
    for label, path in (('AGENT', RESULTS_ROOT / name / 'patches' / f'{task}.patch'),
                        ('GOLD', RESULTS_ROOT / name / 'gold' / f'{task}.patch')):
        print(f'===== {label} PATCH =====')
        print(path.read_text(encoding='utf-8') if path.is_file() else '(none)')


def show_prompt(word=None):
    for i, line in enumerate(PROMPT.splitlines(), 1):
        if word is None or word.lower() in line.lower():
            print(f'{i:4}  {line}')


# --- changing
def _replace_once(text, old, new, where):
    n = text.count(old)
    if n != 1:
        raise ValueError(f'{where}: the old text occurs {n} times; it must occur exactly once')
    return text.replace(old, new)


def edit_prompt(old, new):
    global PROMPT
    PROMPT = _replace_once(PROMPT, old, new, 'prompt')
    print(f'prompt changed, now {len(PROMPT)} chars')


def edit_agent_file(rel, old, new):
    path = AGENT_DIR / rel
    path.write_text(_replace_once(path.read_text(encoding='utf-8'), old, new, rel),
                    encoding='utf-8')
    print(f'{rel} changed')


def reset_all():
    global PROMPT
    PROMPT = BASE_PROMPT
    for rel, text in SUBMISSION_FILES.items():
        if rel.startswith('skills/'):
            (AGENT_DIR / rel).write_text(text, encoding='utf-8')
    print('prompt and skill files back to the built version')


_LOCATE_OBJ = ('args={"literal": "exact message from the issue", '
               '"words": "IdentifierA IdentifierB word #1234"})')
_LOCATE_LIST = ('args=["--literal", "exact message from the issue", '
                '"IdentifierA", "IdentifierB", "word", "#1234"])')
_SHOW_OBJ = 'args={"1": "tests/test_mod.py:30-70", "2": "pkg/mod.py:200-240", "3": "grep:exact text"})'
_SHOW_LIST = 'args=["tests/test_mod.py:30-70", "pkg/mod.py:200-240", "grep:exact text"])'
_BASE_OBJ = 'args={"file": "tests/test_x.py"})'
_BASE_LIST = 'args=["tests/test_x.py"])'

_LIST_FORM_PROMPT = [
    (_LOCATE_OBJ, _LOCATE_LIST),
    (_SHOW_OBJ, _SHOW_LIST),
    (_BASE_OBJ, _BASE_LIST),
    ('Pass the message quoted in the issue as `literal` (a second one as `literal2`), and the '
     'identifiers and distinctive words from the description and traceback in `words`, '
     'separated by spaces',
     'Put the message quoted in the issue after `--literal` (a second one after a second '
     '`--literal`), then the identifiers and distinctive words from the description and '
     'traceback, one per element'),
    ('Always give a script\'s `args` as an object `{"key": "value"}` like the examples here, '
     'never as a list.',
     'Always give a script\'s `args` as a list of strings like the examples here.'),
    ('add each one to `words` exactly as written', 'add each one to the list exactly as written'),
]
_LIST_FORM_SKILL = [
    (_LOCATE_OBJ, _LOCATE_LIST),
    (_SHOW_OBJ, _SHOW_LIST),
    (_BASE_OBJ, _BASE_LIST),
    ('Always pass args as an object.', 'Always pass args as a list of strings.'),
    ('Always give `args` as an object `{"key": "value"}` exactly as in the examples, never as '
     'a list.',
     'Always give `args` as a list of strings exactly as in the examples.'),
    ('`literal` is a message quoted in the issue (a second one goes in `literal2`). `words` '
     'holds the identifiers',
     'After `--literal` comes a message quoted in the issue (a second one after a second '
     '`--literal`); then come the identifiers'),
    ('PR or issue link, separated by spaces;', 'PR or issue link, one per element;'),
    ('Up to six items, keyed 1 to 6:', 'Up to six items:'),
    ('Add `"k": "test_name"` only if it times out.', 'Add `"-k", "test_name"` only if it times out.'),
]


def use_list_form():
    """Skill args as a list of strings, as k12-k19 ran them (the scripts accept both forms).
    Starts from the built prompt and SKILL.md, so run it before any other edit_* call."""
    global PROMPT
    prompt, skill = BASE_PROMPT, SUBMISSION_FILES[SKILL_MD]
    if 'args={' not in prompt and 'args={' not in skill:   # k20 ships the list form itself
        PROMPT = prompt
        (AGENT_DIR / SKILL_MD).write_text(skill, encoding='utf-8')
        print('list form active (the built submission already uses it)')
        return
    for old, new in _LIST_FORM_PROMPT:
        prompt = _replace_once(prompt, old, new, 'prompt')
    for old, new in _LIST_FORM_SKILL:
        skill = _replace_once(skill, old, new, SKILL_MD)
    PROMPT = prompt
    (AGENT_DIR / SKILL_MD).write_text(skill, encoding='utf-8')
    left = [w for w in ('args={', 'as an object') if w in PROMPT or w in skill]
    print('list form active' + (f' - STILL MENTIONS {left}' if left else ''))


print(f'workbench ready: {len(by_id)} tasks, prompt {len(PROMPT)} chars, '
      f'budget {max_time_minutes} min / {max_tool_calls} calls')
