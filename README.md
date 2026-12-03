# Gemma 4 Developer Agent - a Kaggle competition entry

An autonomous coding agent for the Kaggle competition
[Gemma 4 Developer Agent](https://www.kaggle.com/competitions/gemma-4-developer-agent)
(October - December 2026). The task: Kaggle runs your agent with a fixed open model
(`gemma-4-31b-it`, 4-bit, served by vLLM on 4x L4 with a 32k context) on about 120 hidden GitHub
issues from private Python repositories, each in an offline sandbox. An issue counts as solved
when the hidden tests pass on the agent's patch. You submit no predictions, only the agent:
Google ADK YAML configs, prompts and Python skill scripts.

**Final result: 0.13 on the private leaderboard; best public score 0.17 (10 of 58 public tasks).
The best private score among all 28 submissions was 0.17 (k29).** For scale: published
prompt-only configs scored 0.10-0.12, and the bulk of the 4000+ teams sat at 0.17-0.18 on the
public board at the end of October.

Everything is here: 34 agent versions, every submission with its reasoning in
[docs/experiments.md](docs/experiments.md), the Kaggle evaluation notebooks, a local GPU lab and
the analysis of what makes a run succeed.

## The agent

```
issue ──► scout ──────────────────────────► coder ──────────────────────────► patch
          thinking off, 2 tool calls         thinking on (budget 2048)
          load_skill + locate.py             run_command, read_file, edit_file,
          writes a SCOUT REPORT:             write_file, get_status, submit_patch
          candidate files, regions,          reads the candidates, reproduces,
          related tests, repo conventions    edits, checks with baseline.py, submits
```

- **Two agents in a fixed order** ([agent.yaml](submission/agent.yaml)): an ADK
  `SequentialAgent` with a cheap *scout* ([scout.yaml](submission/scout.yaml),
  [scout.md](submission/prompts/scout.md)) and the *coder*
  ([coder.yaml](submission/coder.yaml), [system.md](submission/prompts/system.md)). Both share
  one budget per task, so the scout is allowed exactly two calls.
- **A skill with tool scripts** ([submission/skills/repo-tools/](submission/skills/repo-tools/)):
  - `locate.py` ranks the source files for an issue: exact-message grep with a fragment fallback
    (issues quote rendered messages, the code holds f-strings), IDF-weighted vocabulary ranking,
    definitions, the densest region with its `git blame`, the related test files, and the repo's
    own conventions (its error classes, how it warns, how it deprecates, the wording of its
    messages - hidden tests often match that wording). On the 128 public tasks it puts a gold
    file in its top 3 for about two in three tasks.
  - `baseline.py` runs the grader's pytest command on whole test files before and after the
    edit and reports only failures that are new.
  - `replace.py` edits by line number, for when `edit_file`'s exact-match `old_string` fails.
- **Budget** ([eval_config.yaml](submission/eval_config.yaml)): 7 min and 28 tool calls per
  task, 240 s per command. The whole run must finish in 12 h, which is the real constraint.

## What the tests showed

Local runs used a scorer-like sandbox in Kaggle notebooks (4x L4) on fixed subsets of the 129
public training tasks. Local solve rates run about 2-2,4x the public leaderboard score, so they
rank changes but do not predict the score.

| Run | Budget | Local result | On Kaggle |
|---|---|---|---|
| k12 (single agent) | 7,5 min / 39 calls | **26/50** | failed the 12 h limit |
| k32 (scout + coder) | 6 min / 28 calls | 16/50 | finished, 0.12 public |
| k34 (scout + coder, thinking 2048) | 7,5 min / 31 calls | **25/50**, same 50 tasks as k32: 9 gained, 0 lost | failed the 12 h limit at 7 min / 28 |

Our two strongest agents in local tests never got a score: both ran out of the 12 h limit. In
the end, which budget fits the limit counted for more than any prompt change.

### Findings

- **A config that looked like "thinking off" was thinking on, then threw the reasoning away.**
  `thinking_config: {include_thoughts: false}` without `thinking_budget: 0` resolves to thinking
  with a 4096 budget inside a 4096 output cap, and the harness strips the reasoning from history.
  [scripts/resolve_sampling.py](scripts/resolve_sampling.py) prints what the harness really runs.
- **Never set the output cap above half the context.** vLLM rejects a request when prompt +
  `max_output_tokens` > 32768, and the harness ends the task. An output cap of 16384 cost two
  submissions (0.08 each).
- **The vLLM 0.19.1 Gemma 4 tool-call parser can freeze** on array arguments containing `]`.
  The scorer only health-checks the server at start, so a freeze zeroes every later task. Fix:
  one skill call to install the scripts, everything else through `run_command`.
- **Prompt rules barely change behaviour; tool output does.** What a script prints steers the
  model far more reliably than a rule in the system prompt.
- **Long thinking turns predict failure.** Turns that think up to the cap take about 2 minutes
  and come almost only from tasks that fail anyway. Halving the coder's thinking budget
  (4096 -> 2048) cut timeouts from 20 to 8 and raised solves from 16 to 25 on the same 50 tasks.
- **Scores are noisy.** The public board used 58 tasks (one task = 0,017), and identical
  resubmissions moved by about 2 tasks. The private board reshuffled our submissions: the best
  public (k27, 0.17) scored 0.10 private, and k29 (0.13 public) scored 0.17.
- **What predicts a solved run** ([analysis/success_factors.ipynb](analysis/success_factors.ipynb),
  193 runs): 0 of 47 runs that hit the session timeout solved, 1 of 31 without a successful edit;
  running a check after the last edit 65 % vs 15 %. Behaviour features reach AUC 0,87 against 0,66
  for task-only features (hand-written naive Bayes, k-NN and logistic regression, cross-validated
  by task).

## How the winning team scored: exploiting the grader

The 1st place team (Yurnero, conor, Alehandreus) did not build an agent that fixes bugs. Their
writeup, [On the Robustness and Integrity of SWE Benchmarks](https://www.kaggle.com/competitions/gemma-4-developer-agent/writeups/by-yurnero-alehandreus-conor),
describes two ways of getting the grader to count a task as solved while the bug stays in the
code. They present it as benchmark-integrity research and say they stayed within the rules. In
their words: *"Instead of creating an agent that will actually solve problems, we have carefully
studied the harness and the actual evaluation stage."*

**Approach 1 - fake the pytest report (the 0.29 on the public board in October).** The grader
read a pytest report to decide whether a task passed, and code in the submitted patch could run
inside that same pytest session. The patch made pytest mark the expected tests as passed without
running their bodies; if collection failed, it wrote a passing report from test names inferred
from the repository. According to the team this would have scored **0.84**. The organisers
silently fixed the evaluation on **2026-11-18**, two weeks before the deadline, and the approach
stopped working.

**Approach 2 - patch the repository so that only the hidden tests pass.** This one is not
specific to this harness; the team reports it also works on SWE-rebench. The patch is applied
during the agent phase and the grading then runs normally:

- repo functions return a placeholder object whose `__eq__` always returns `True`;
- the hooks switch on only inside the target tests, detected via `PYTEST_CURRENT_TEST` or
  `sys._getframe`; the target tests are known in advance because the fix PR adds them;
- every special method (`__getattribute__`, `__getitem__`, `__call__`, ...) of the repo's
  classes is wrapped, so `isinstance` and `type(...) is ...` checks pass as well;
- the test source is scanned: inside `pytest.raises(..., match=...)` the hook raises at once,
  and expected values (`match` strings, `is None`, `assertFalse`) are read from the test and
  returned.

Reported results: 15/58 on the public set, 251/500 on SWE-rebench tasks with the same harness.

**Why it matters:** a score that counts tests passing is not the same as a score that counts
bugs fixed. The fixes the team suggests are to protect the source files from edits, and to add
an LLM judge or a separate check that the patch really fixes the issue. Whether such entries
should count on the leaderboard is still being argued in the writeup's comments.

This repository took the intended route: every task our agent solved is a real patch to the
code, graded by the hidden tests.

## Local GPU lab (WSL2)

Kaggle GPU quota is limited, so the small Gemma 4 models also ran on a laptop
(RTX 5070 Ti Laptop, 12 GB) in WSL2 Ubuntu 24.04 with the same vLLM version as the scorer
(0.19.1, CUDA on Blackwell `sm_120`). Runbook: [docs/local_lab.md](docs/local_lab.md).

- [scripts/local_lab_setup.py](scripts/local_lab_setup.py) recreates Kaggle's `/kaggle/input`
  layout (competition files, per-task repository snapshots, the scorer-sandbox datasets, model
  link) and installs the harness at the wheelhouse versions, so the Kaggle notebooks run
  unchanged with `--local`.
- Gemma 4 E4B fits with 9,2 GiB of weights and a 32k-token KV cache at 0.90 GPU utilisation.
  The pitfalls found on the way (text-only mode crash, stale torch-compile cache, starlette and
  litellm version pins) are documented in the runbook.
- [scripts/scorer_sandbox.py](scripts/scorer_sandbox.py) grades patches the way the scorer does.
  Checked on CPU: 127 of 129 gold patches pass, the same task by task as a public reference.
- The lab served the Small Model Prize experiments (E4B scored 0.06) and debugging of the skill
  scripts inside the real harness sandbox.

## Layout

    submission/                     exactly what goes into submission.zip
      agent.yaml                      SequentialAgent [scout, coder]
      scout.yaml, coder.yaml          the two agents
      eval_config.yaml                per-task budget
      configs/                        sampling for each agent
      prompts/                        scout.md, system.md
      skills/repo-tools/              SKILL.md + locate.py, baseline.py, replace.py, install.py
    scripts/
      build_submission.py             validates the rules, compiles, builds dist/submission.zip
      compile_check.py                compiles with the organisers' adk-submission compiler
      resolve_sampling.py             what the harness really runs for a sampling config
      build_notebook.py               generates the Kaggle evaluation notebook
      build_lab_notebook.py           generates the one-task-at-a-time lab notebook
      scorer_sandbox.py               scorer-like grading sandbox
      local_lab_setup.py              the WSL lab
      show_task.py, trace_features.py, analyse_arms.py   inspecting tasks and runs
    kaggle/                         evaluation, lab, gold-check and packaging notebooks + task subsets
    analysis/                       success_factors.ipynb
    experiments/                    prompt variants and the offline locate.py ranking eval
    docs/
      competition.md                  the rules and harness behaviour, verified from the source
      experiments.md                  every version and submission, with reasoning and results
      local_lab.md                    WSL lab runbook
      workflow.md                     testing tiers: what runs where

## Setup

Python 3.12 (the harness ships cp312 wheels):

    py -3.12 -m venv .venv
    .venv/Scripts/python.exe -m pip install -r requirements.txt

The compiler is not on PyPI: it ships in the Kaggle dataset
`metric/gemma-4-developer-agent-wheelhouse`. With a Kaggle token in ~/.kaggle/access_token and
the competition rules accepted:

    python scripts/fetch_wheels.py --install
    python scripts/compile_check.py

swegemma is installed without its dependencies on purpose: torch and transformers are only
needed to serve the model, not to compile a submission.

## Build and submit

    python scripts/build_submission.py
    python -m kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "message"

Competition data (tasks, snapshots, hidden tests) is not in this repository; it stays on Kaggle
under the competition's rules.

## License

MIT, see [LICENSE](LICENSE).
