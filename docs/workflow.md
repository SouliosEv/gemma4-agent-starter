# How to work on this

Three places where work happens: your laptop (free, fast, no model), a Kaggle notebook
(real model, costs GPU quota), and the leaderboard (one submission per day, 6-10 h to score).
The whole craft is doing as much as possible on the laptop and spending quota only on the
questions that actually need the 31B model.

## The hardware you have

- RTX 5070 Ti Laptop, 12 GB VRAM. The competition model needs 16-18 GB plus KV cache, so it
  will never run here. The small official variants (`gemma-4-e2b`, `gemma-4-e4b`) do fit.
- Docker Desktop installed (daemon currently stopped).
- Kaggle: 30 h of GPU per week, resets Saturdays. One eval run of 20 tasks is roughly 2-3 h,
  so budget about 8-10 runs a week, and remember a full submission scores on Kaggle's own
  machines and does **not** consume your quota.

## Tier 0 - what the laptop can do today, in seconds

```
python scripts/build_submission.py     # rules + official compiler + dist/submission.zip
python scripts/compile_check.py        # just the compiler
python scripts/resolve_sampling.py     # what the harness REALLY runs (see below)
python scripts/build_notebook.py       # regenerate the Kaggle notebook from submission/
```

`resolve_sampling.py` earns its place: what you write in `configs/sampling.yaml` is not what
runs. The compiler merges your file with the organisers' defaults and fills in whatever you
left out. We wrote `thinking_config: {include_thoughts: false}` meaning "thinking off", and it
resolved to thinking **on** with a 4096 budget inside a 4096 output cap - for five configs
(k3-k8), with the reasoning stripped from every reply and deleted from the history. Two seconds
of checking would have caught it. Run it after every change to that file.

This catches every structural mistake: a model name typo, a `!include` that does not resolve,
an out-of-range sampling value, a file type the harness rejects. It cannot tell you whether a
prompt change helps. Run it after **every** edit - it costs two seconds and a failed submission
costs a day.

## Tier 1 - reading the evidence (the highest-value laptop work)

After a Kaggle run, download `results/` from the notebook output. It contains, per task:

```
results/run_01/
  summary.json          resolution rate, per-repo breakdown, errors
  task_results.jsonl    one line per task
  patches/<id>.patch    exactly what the agent produced
  test_outputs/<id>.log pytest output from verification
  traces/trace_<id>.json full session: every thought, tool call and token count
  logs/<id>.log         readable transcript of the agent session
```

Reading these is where the real insight is, and it needs no GPU. The questions worth asking:

- **Did the agent produce a patch at all?** Empty patch means it never found the code, or ran
  out of budget. Fix: prompt guidance on searching, or a larger budget.
- **Did it patch the right file?** Compare `patches/<id>.patch` against the task's gold `patch`
  in `tasks.jsonl`. Wrong file = a localisation problem, which is what `search_similar_code`
  and the code graph tools exist for.
- **Right file, failing tests?** That is a reasoning problem - the model understood where but
  not what. Prompt examples help more than budget.
- **Did it burn the budget on exploration?** The trace shows tool calls in order. If 30 of 40
  calls are `read_file`, the analyzer sub-agent idea from the organisers' sample is worth trying.
- **Did it touch test files?** Those edits are discarded before scoring, so they are pure waste.

## Tier 2 - the full loop locally with a small model (optional, half a day to set up)

Possible but not free. The harness assumes Linux: `/workspace`, bash commands, pytest in a
sandbox. So this means WSL2 (Ubuntu + Python 3.12 + the wheelhouse wheels) or the container
images the competition ships in `docker/Dockerfile.sandbox`. Then serve `gemma-4-e2b-it-qat-w4a16-ct`
or `gemma-4-e4b-it-qat-w4a16-ct` locally and run the evaluator against the *small* snapshots -
`httpx_3672` is 1,5 MB and the `requests_*` tasks are about 36 MB each, versus 200-335 MB for
fastapi.

What this buys: proof that the agent loop works end to end - prompt renders, tools fire,
`submit_patch` produces a diff, budgets behave. What it does **not** buy: any signal about
quality. A 2B model will solve roughly nothing, and a prompt tuned against it would be tuned
against the wrong model. Treat it as a plumbing test, never as a measurement.

My advice: skip this until something breaks on Kaggle in a way the logs do not explain. The
same half day spent reading traces from a real run is worth more.

## Tier 3 - the Kaggle eval notebook

```
python scripts/build_notebook.py
.venv/Scripts/kaggle.exe kernels push -p kaggle
```

`kaggle/gemma4-agent-eval.ipynb` embeds `submission/` verbatim, so it always tests what the repo
contains - regenerate it after every change. It runs the same fixed 20 tasks from
`kaggle/eval_subset.json` (proportional to the published repo mix) and prints a resolution rate.

### Arms: several configs in one run

The notebook evaluates a list of **arms** defined in `CELL_ARMS_TEMPLATE` in
`scripts/build_notebook.py`. Each arm is a prompt plus a generation config, and every arm sees
the same tasks in the same session. That matters twice over: the vLLM startup (about 25 min of
quota) is paid once instead of once per config, and the comparison becomes **paired** - you can
read which individual tasks flipped, which is far more sensitive than comparing two rates from
two different runs.

```
python scripts/build_notebook.py                              # all arms, 20 tasks
python scripts/build_notebook.py --arms A_current,B_think_on   # just two, if quota is tight
python scripts/build_notebook.py --subset kaggle/eval_subset_45.json   # confirmation run
```

Budget about 1,5 h of quota per arm on the 20-task subset. Results are written to disk after
every task and checkpointed after every arm, so a session that is cut short still leaves
everything measured up to that point usable.

Prompt variants under test live in `experiments/prompts/` and are **not** part of
`submission.zip` - only `submission/prompts/system.md` ships.

Note on statistics: with 20 tasks, **one task is worth 0,05**. A change from 4 to 5 solved tasks
is noise, not progress. Only act on differences of 3+ tasks, or re-run to confirm. This is the
single easiest way to fool yourself in this competition. `kaggle/eval_subset_45.json` is a
superset of the 20 and halves that band to 0,022 for a confirmation run; the earlier k3-k8
numbers stay comparable on their own 20.

If the session only gets one L4 instead of four, the notebook automatically falls back to the
12B model. Those runs are useful for smoke-testing but are not comparable to 31B runs - note
which model produced each number.

## The lab - cheap iteration (kaggle/lab/)

`kaggle/lab/` holds a second notebook, generated by `scripts/build_lab_notebook.py`. It is NOT
pushed to Kaggle by default; push it when you want it:

    python scripts/build_lab_notebook.py
    kaggle kernels push -p kaggle/lab        # one batch run, about 0,2 h, proves it works

After that it simply exists in your Kaggle account. Open it, hit Edit, run cells 1-5 (about
seven minutes: wheels, then 31B across four L4s), and then edit and re-run only the last cell:

    run_variant('my_idea', task_ids=['rich_3905'], prompt=new_prompt)
    run_variant('longer', task_ids=QUICK[:2], budgets={'max_time_minutes': 6})
    scratch_check('my_idea')     # did the agent write junk into /workspace?

Nothing stays warm between visits - each session pays the seven minutes again. What you avoid is
paying it per variant: five prompts in one session cost one startup instead of five.

**An interactive session bills GPU quota continuously, including while you think.** Stop the
session the moment you finish. Batch runs bill only execution. The lab wins for a focused hour
of several variants; it loses badly if left open.

Lab results never enter `docs/experiments.md` - the subsets are small and ad hoc. The lab says
"is this idea worth measuring"; the eval notebook says what it scores.

## Tier 4 - submitting

```
python scripts/build_submission.py
.venv/Scripts/kaggle.exe competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "<what changed>"
```

One per day, 6-10 h to score, about half the tasks shown on the public leaderboard. Log every
single one in `docs/experiments.md`: date, what changed, local eval rate, public score. Without
that log you will lose track of which change bought which point.

## The loop, in order

1. Form a hypothesis about **one** thing ("the 4096 output cap truncates large edits").
2. Change only that in `submission/`.
3. `python scripts/build_submission.py` - must compile.
4. `python scripts/build_notebook.py && kaggle kernels push -p kaggle` - wait for the run.
5. Compare the rate against the previous run on the same 20 tasks. Differences under 3 tasks
   mean nothing.
6. Write the row in `docs/experiments.md`.
7. If it won, submit it; otherwise revert and take the next hypothesis.

## What you can do without me

- Read `logs/` and `traces/` from a finished run and write down *why* each failure happened.
  Pattern recognition across 20 failures is the most valuable thing in this project, and it is
  ordinary reading.
- Write prompt variants in `submission/prompts/system.md`. You know what a good bug-fix workflow
  looks like from your own work; the prompt is just that workflow written down for a weaker model.
- Keep `docs/experiments.md` honest, including the runs that made things worse.
- Watch the competition forum and the public leaderboard. When the top score jumps, somebody
  published something.
- Check quota before planning a session: `.venv/Scripts/kaggle.exe quota`.

## Current open questions

1. Thinking on vs off - **being measured in k9**, as arms A/B/C of one run. Until k9 we had
   never actually tested it, and worse, had never actually run with it off: see the note at the
   top of `docs/experiments.md`.
2. Is 4,5 min per task the right budget? Container setup does not count against it, but it does
   count against the 12 h total. Traces will show whether tasks end by timeout or by submission.
3. Does the read-only analyzer sub-agent (`agent_tool` with `skip_summarization: true`) buy
   enough context headroom to be worth the extra model calls?
