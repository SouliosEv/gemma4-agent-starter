# Project context: Gemma 4 Developer Agent (Kaggle)

Handoff from an earlier Claude conversation. Read this before working in the repo.

## Who and why
- Owner: Vangelis (GitHub: SouliosEv). Backend developer (Java, DevOps), CSE background with a
  thesis on Apache Spark; some earlier Kaggle/ML notebook experience.
- Goal: compete in https://www.kaggle.com/competitions/gemma-4-developer-agent
- Works in VS Code on a laptop whose GPU is too small to serve the competition model locally.

## The competition (verified 2026-10-11 against HARNESS_README.md from the Data tab;
## full detail with section references in docs/competition.md)
- Submit `submission.zip` containing an agent config (Google ADK Agent Config YAML + prompts,
  optional LoRA adapters and skills). No predictions.
- (2026-10-31, official pages: four base models are allowed - 31b, 12b, e4b, e2b, all
  qat-w4a16-ct - one per submission; the 12 h limit is official, setup included, grading not.)
- Kaggle runs the agent with the fixed model `gemma-4-31b-it-qat-w4a16-ct` (vLLM, 4xL4,
  32768-token context) on about 120 hidden GitHub issues from private Python repos, one after
  another, each in an offline sandbox at /workspace.
- Score = fraction of issues whose hidden tests pass. Public leaderboard uses about half.
- Limits: 1 submission per day; scoring takes about 6-10 h; whole run must finish in 12 h or the
  submission fails; zip under 3 GiB unpacked; allowed file types
  .yaml .yml .md .txt .py .json .safetensors; LoRA rank <= 128, up to 8 adapters.
- Dates (23:59 UTC): paper track 2026-11-12, entry deadline 2026-11-25, final submission 2026-12-02.
- Tools available to the agent: run_command, read_file, edit_file, write_file, get_status (free),
  submit_patch (free), search_similar_code, get_code_neighbors, get_code_subgraph.
- Our `eval_config.yaml` IS read by the harness. Its defaults without us: 60 min, 100 tool calls,
  500 turns, 300 s per command - 120 x 60 min would blow the 12 h limit, so the override matters.
- Not overridable: command output is cut at 5000 chars, `read_file` at 150 lines / 10000 chars.
- Context does not simply overflow: ADK events compaction runs at a 14336-token threshold, and a
  patch is extracted automatically even if the agent never calls `submit_patch`.
- Scratch files left in /workspace end up in the patch; reproductions belong in /tmp.
- The organisers' own sample runs thinking ON (budget 4096) with a 16384 output cap; our v1 runs
  thinking off with 4096. Unresolved - needs an A/B on the public tasks.
- Reported by other teams (unverified): prompt-only configs score 0.10-0.12, top public 0.15 in
  late September.
- Public training data: 129 tasks (fastapi 67, rich 48, requests 13, httpx 1), mounted in
  competition notebooks at /kaggle/input/competitions/gemma-4-developer-agent/.

## What exists in this repo
- `submission/agent.yaml` - root agent (model, tools, prompt, sampling)
- `submission/eval_config.yaml` - per-task budgets: 7.5 min, 28 tool calls, 80 turns, 240 s/command
- `submission/configs/sampling.yaml` - temperature 0.2, top_p 0.95, 8192 output tokens (never more),
  thinking_budget 4096, include_thoughts true
- `submission/prompts/system.md` - system prompt (main lever before fine-tuning)
- `scripts/build_submission.py` - validates the rules, runs the official compiler, builds
  `dist/submission.zip`
- `scripts/compile_check.py` - compiles submission/ with the organisers' adk-submission compiler
  the same way the scorer does (stub tools, real limits and generation constraints)
- `scripts/resolve_sampling.py` - prints what the harness REALLY runs for sampling.yaml, after
  the organisers' defaults are merged in. Run it after every change to that file
- `experiments/prompts/` - prompt variants under test; NOT shipped in submission.zip
- `kaggle/eval_subset_45.json` - larger subset (contains the 20) for confirmation runs
- `docs/competition.md` - the verified spec, read from HARNESS_README.md
- `docs/experiments.md` - one row per submission
- `analysis/success_factors.ipynb` - what predicts a solved task, from 193 31B runs (features from
  `scripts/trace_features.py` -> `analysis/run_features.csv`); hand-written naive Bayes / k-NN /
  logistic, cross-validated by task. Runs in WSL (pandas DLLs are blocked on Windows). Findings:
  0/47 runs that hit the session timeout solved, 1/31 without a successful edit; checking after
  the last edit 65 % vs 15 %; behaviour AUC 0.87 vs 0.66 for task-only features.
- `data/` (git-ignored) - local copy of HARNESS_README.md, tasks.jsonl and the sample submission
- `vendor/wheels/` (git-ignored) - the ADK/swegemma wheels from the Kaggle wheelhouse dataset

## Competition over (2026-12-08) - read this first
- Final: private 0.13. k33 and k34 both failed the 12 h limit; the 6.5 min / 28 hedge was never
  submitted. Best private of all 28 submissions: k29 0.17. The repo is PUBLIC since 2026-12-03
  (README rewritten, MIT license).
- **Local clean-up 2026-12-08: the WSL lab is gone** - `~/gemma-lab/.venv`, `~/models/e4b`,
  `/kaggle/input`, the locate-eval clones and the pip caches were deleted (WSL disk 39.4 -> 3.8 GB),
  and `runs/*/scorer` (copied Python runtimes) too. Everything below about the local lab describes
  what existed; `docs/local_lab.md` rebuilds it. Kept: `.venv`, `data/`, `vendor/`, run traces.

## Current state (2026-11-15)
- **Branches: only `main` and `e4b`.** `main` is the 31B agent; `e4b` is the same tree with
  `model: gemma-4-e4b-it-qat-w4a16-ct` (keep it in sync with main; only agent.yaml differs).
  Every older branch tip is kept as a tag: `archive/k21-object-form`, `archive/k22`, `archive/k23`
  (ready.py, install/show/probe/replace scripts, naive Bayes), `archive/k24`, `archive/e4b`
  (the escape warning). `git checkout archive/k23 -- <path>` brings a file back.
- **submission/ on main = k16 (f6aae7f, our best 0.17) + Vangelis's own system.md edits +
  locate.py printing the locate instructions itself (usage text, NEXT block, BY HAND fallback) +
  a SKILL.md description listing what locate.py does.** Only two scripts: locate.py, baseline.py
  (the k16 versions; the later install/show/probe/replace/ready scripts are in the archive tags).
- **Config (k27, 2026-11-17): 7.5 min / 28 calls** (k16's budget; 7.5 / 33 failed 12 h as k25, 6 / 33
  scored 0.12 as k26) **/ 240 s per command / 80 turns; output 8192, thinking_budget 4096,
  include_thoughts true, temperature 0.2, top_p 0.95** - what every ~9-of-58 score ran with.
- **NEVER raise max_output_tokens above 8192.** k23 and k24 (16384 / 8192) both scored 0.08: vLLM
  rejects a call when prompt + max_output_tokens > 32768 (`vllm/entrypoints/openai/engine/
  serving.py:760`) and the harness ends the task (`agent_runner.py:1039`). With 16384 every prompt
  above 16384 tokens failed - 11 % of our local runs, 12 % of the solved ones.
- **Vangelis writes `submission/prompts/system.md` himself. Claude never edits it**; it advises
  with facts checked in the harness code or the task data, and changes scripts, configs, SKILL.md.
- k34 (cab0ac5, k33 + coder thinking_budget 2048, 7 min / 28 calls) submitted 2026-12-01 as 59217907, pending. Smoke at 7.5 / 31: 25/50 vs k32 16/50 (same tasks).
- k33 (9f05d5f, k32 + scout loop fix + CONVENTIONS message style, 7 min / 31 calls, thinking 4096) FAILED the 12 h limit.
- Scores: k32 0.12 (pipeline at 6 / 28, finished), k31 failed 12 h (pipeline at 7.5 / 28), k30 0.13, k29 0.13 (k27 + CONVENTIONS; locate never called, so = k27 redrawn), k28 0.12, k27 0.17 (10, 7.5 / 28, ties k16), k26 0.12 (6 / 33), k25 failed 12 h (7.5 / 33), k21 0.15 (9),
  k22 failed 12 h (8 min), k23 0.08, e4b 0.06 (4 of 58; small-model top 0.12),
  k24 0.08. Not yet submitted: the current main.

## Status (2026-10-28, evening)
- Competition joined, rules accepted, Kaggle API token installed at ~/.kaggle/access_token.
- Repo is in git and pushed to the private https://github.com/SouliosEv/gemma4-agent-starter.
- Python 3.12 venv at .venv with kaggle, google-adk 1.36.1, adk-submission 0.2.13, swegemma 0.2.11
  (installed --no-deps; torch/transformers deliberately left out, they are not needed to compile).
- Two submissions scored: v1/k3 **0.05**, k7 **0.03**. The public set is about 60 tasks, so those
  are 3 and 2 solved - one task apart, i.e. indistinguishable. Local eval: k3 2/20, k4 2/20,
  k7 3/20, k8 3/20. Flat across five configs.
- **The bug that probably explains it (found 2026-10-27): k3-k8 never ran with thinking off.**
  `thinking_config: {include_thoughts: false}` with no `thinking_budget` resolves to thinking ON
  with a 4096 budget inside a 4096 output cap, and adk_submission then strips the reasoning from
  each reply and deletes it from the history on every later request. The agent reasoned every
  step and lost the reasoning immediately. `scripts/resolve_sampling.py` now checks this; to
  disable thinking you must write `thinking_budget: 0`. Full write-up at the top of
  `docs/experiments.md`.
- k9 (2026-10-27, four arms on the same 20 tasks): A = what k3-k8 really ran 3/20, 12 timed
  out. B = thinking on and kept 4/20, 14 timed out. C = thinking off 5/20, 0 timed out,
  median 97 s. D = B plus a get_status prompt 4/20, identical to B, so that idea is a null
  result. Arm C was submitted as 57710940.
- **k9 was measured correctly and interpreted wrongly (2026-10-28).** Every arm had the same
  4,5 min cap, so what k9 really measured is which config survives a short clock, not which
  config is better. A public one-change-at-a-time ablation over all 129 tasks (Kaggle
  discussion 746250) ranks the same three conditions the other way round: thinking on with
  summaries kept 48/129, summaries stripped 35, thinking disabled 23. Thinking needs a longer
  per-task budget. 57710940 is our weakest config, not our best.
- **The public top is 0.24 and the whole bundle is published**, inline in
  `honghanhhh/gemma-4-baseline-lb-0-24` (a byte-for-byte fork of the 0.22 config in
  `flexonafft/gemma-4-budget-aware-coding-agent-v2`). Five teams share 0.24; 863 teams compete
  and the bronze cut was a 124-team tie. Its config: out 8192, thinking_budget 4096,
  include_thoughts **true**, 8 min, 28 tool calls, 240 s per command.
- **Scores are in 58ths, not 60ths.** The board truncates to 2 decimals and 58 is the only
  public task count that reproduces the distinct scores on it. One task is 0,0172: our 0.05 is
  3 tasks, k7's 0.03 is 2, the top 0.24 is 14. Identical resubmissions vary by 1,4-1,8 tasks,
  so the 11-task gap to the top is real.
- **Three submissions scored: k3 0.05 (3 of 58), k7 0.03 (2), arm C 0.01 (1).** Arm C was our
  best local config and our worst public one, which retires the local eval as a config ranker.
- **k10 scored 0.12 (7 of 58)**, up from k3's 0.05 (3) - the best public score so far. **k11
  scored 0.15 (9 of 58; 57781173)**, our best. **k12 submitted 2026-10-31 as 57833047**
  (7,5 min / 39 calls, PR-reference lookup, locate.py literal bug fixed), pending; its 50-task local
  run is eval notebook v12.
- **k12 local run (2026-10-31): 26/50** on eval_subset_fastapi50 in the scorer-like sandbox (fastapi
  20/40). Locating now mostly works (wrong file 2/24 failures); the biggest failure class is right
  file + wrong fix (12). The model never passed a PR ref (prompt line ignored) and made 10 malformed
  skill calls. Public-task rates run roughly 2x the leaderboard (the 0.24-class ablation: 48/129
  locally), so 52 % here is not 0.52 public; output in runs/k12_fastapi50/ (git-ignored).
- **Board on 2026-10-31: 4246 teams.** One team at 0.29 (Yurnero/samson8, 18 submissions,
  nothing published), 6 at 0.24, 58 at 0.22. The mass sits at 0.17-0.18 (1372 teams), where the
  published bundles land on redraws. Our 0.15 is rank 2292, about the median.
- **k10 submitted 2026-10-28**: the config both best-measured public bundles share, with their
  prompt merged with ours, plus three Budget-Fit rules. Local 2/14 against arm C's 5/14 on the
  same tasks - not treated as blocking, given the arm C inversion above.
- **k10 local run, the parts worth trusting:** pytest appears in 14/14 traces against 1/20 for
  arm C, so the verification rules work. But thinking costs 14,8 s per tool call against 3,7 s,
  7 of 14 tasks used all 28 calls, and the three tasks C solved that k10 lost all died at
  exactly 28 calls. No task running past 360 s ever resolved. With thinking on you get about 28
  productive calls; the next prompt change must make the locate phase cheaper, not richer.
- 120 tasks at k10's measured pace projects 11,7 h against the hard 12 h limit. Vangelis chose
  to ship 8 min as published rather than drop to 6 min (10,3 h). Revisit if the run errors.
- GPU quota: about 0,5 h left after the k11 smoke run, refreshes 2026-10-31. A 4xL4 session burns
  quota at about 2x wall clock; vLLM startup is about 9 min. Use `build_notebook.py --deadline-min`.
- **k11 smoke run (2026-10-29): 3/5, skill works in the harness.** It found three defects, all
  fixed: `write_file` cannot reach /tmp (also in the scorer), baselines were recorded after the
  first edit (`baseline.py` now stashes edits for the recording run), malformed first `locate.py`
  calls copied from angle-bracket placeholders. Details in `docs/experiments.md`.

- **k11 (2026-10-29, built, not evaluated): time is the only budget, and the prompt was rebuilt
  around locating.** eval_config 28 -> 45 calls and 8 -> 6 min. The caps are not interchangeable:
  the CALL cap is gated on `count_tool_call` (`context.py:471-482`) so `submit_patch` survives it,
  while the TIME cap (`context.py:524+`) refuses every tool including `submit_patch`. Raising calls
  without shortening the clock projected 13,4 h against the hard 12 h limit; 6 min x 45 calls
  reprojects to about 11,7 h, the same as k10. `max_time_minutes: 6` is the one value where we
  differ from the published 0.24 bundle - revisit it first if k11 scores below k10.
- **k11 prompt: 10908 -> 5456 chars.** Removed: the numeric CALL PLAN (nothing in the harness ever
  tells the agent its call number - `tools/execution.py:128` - and k9 arm D tested that prompt rule
  and was a null result); the two-try verify limit; the "three prose replies end the session" bullet
  (false - it is four, the harness nudges three times first via `max_nudges = 3`, and the tree is
  graded either way; the failure mode it guarded was a symptom of the k3-k8 stripped-reasoning bug);
  the six-class taxonomy as a classification step, keeping its three real location priors as one
  line. Added: Locate as an explicit priority ladder - P1 `git blame -L`, P2 run the reproduction,
  P3 grep the quoted error literal then the vocabulary-ranking grep, P4 the region **and the
  module's test file** - then a baseline gate that runs that test file once before editing.
- **`git blame` works in the sandbox.** HARNESS_README.md:263 - snapshots are built by
  `git fast-export` up to `base_commit` into a fresh repo, so all history BEFORE the bug exists and
  only the fix is missing. `git log -p` and bare `git log` are traps: output is cut at 5000 chars.
- **The three graph tools are deregistered in agent.yaml.** The harness injects its "## Code
  Intelligence Tools" section only when they are registered (`agent_runner.py:456-466`), so
  registering them cost about 1900 chars per request to advertise tools the 0.24 prompt then had to
  forbid. Note for the record: the ban line was THEIRS verbatim, and the claim that the tools "only
  accept exact fully-qualified ids" was ours and is false - `resolve_node_name`
  (`graph/graph_utils.py:341`) matches bare symbols, and `retrieval_utils.py:824` has a lexical
  keyword fallback. Their empirical "they return nothing useful" may still hold; we never tested it.
- **The k11 prompt changes are reasoned, not measured.** Two fix real defects: "ignore pre-existing
  failures" was unusable with no baseline to compare against, and the module's test file is the
  nearest visible proxy for the hidden test's fixtures and assertion style. The rest came from
  Claude's own debugging practice, which runs on a much larger model with a much larger budget, so
  transfer to a 31B model with about 24 calls is unproven. Do not treat them as evidence.
- **k11 prompt rule (2026-10-29): only what the model cannot know or would not do on its own.**
  Cut: everything a coding model does by itself with thinking on (spec checklist, search-term
  brainstorming, "fix the cause", "keep backward compatibility", unittest syntax), everything
  stated twice, and everything a tool or the harness already says - the harness injects the
  budget, the 5000-char output cap, the offline/no-install rule, the "search only /workspace"
  rule and the final-text-response rule (`agent_runner.py:340-475`); `edit_file`'s docstring
  covers old_string matching; ADK injects `agent.yaml` `description:` (removed). The harness ALSO
  announces the call allowance, so the earlier note that nothing tells the agent its call number
  is only true of the running count, not the allowance. 5456 chars, below the 0.24 bundle's 6985.
- **k11 skill `submission/skills/repo-tools/` (2026-10-29).** `locate.py`: literal grep with a
  fragment fallback (issues quote rendered messages, source holds f-strings), IDF-weighted
  vocabulary ranking, definitions, densest region + `git blame`, related tests by import.
  `baseline.py`: the grader's exact pytest command on whole files, reports only failures new since
  the first run, refuses to record a baseline where zero tests ran. Verified: scripts run inside
  the task sandbox via `AdkSandboxCodeExecutor` with the same budget gate; `run_skill_script` does
  not need `load_skill` first; directory name must equal the kebab-case frontmatter name; `.sh` is
  not an allowed file type. Ranking vs gold patches on 128 public tasks (terms from a heuristic
  extractor, not the model): top-1 38 %, top-3 67 %, against 27 % / 52 % for the old ranked grep.
  Strong on requests+rich (52 % / 74 %), weak on fastapi (25 % / 61 %), where 4000-line files
  with Doc() annotations mention everything; BM25-style length normalisation made it worse
  (top-3 67 -> 46 %) and was reverted. In 31 of 67 fastapi tasks the hidden tests go only into
  NEW files, so no related-test finder can hit them. Eval harness kept in the session scratchpad.
- Archived prompts: `experiments/prompts/system_k9.md`, `system_k10.md`.
- **k16 0.17, k17 0.15, k18 failed (12 h runtime at 8 min / 35 calls), k19 0.13 (58072166).**
- **k20 submitted 2026-11-08 as 58122978** (commit 0febf3e): k19 + call plan + `show.py` + `locate.py` printing its region +
  list-form skill args + two `locate.py` output fixes. Details in docs/experiments.md (k20 rows).
- **The lab (2026-11-08):** `kaggle/lab` + `scripts/lab_workbench.py` run one task at a time in
  the Kaggle editor (`run_one`, `show_trace`, `edit_prompt`, ...). Lessons from 9 runs:
  - **The model closes `file_path` with a backtick** (`'scripts/show.py`,skill_name:'`), so
    `run_skill_script` answers "Argument 'skill_name' is required" and the model repeats the
    identical call, believing it forgot skill_name. Object-form args made it far worse (7/21
    first calls, never recovered); the list form slips later and sometimes recovers. It happens
    in `read_file` too once more args follow the path. Broken skill calls do NOT count against
    the call cap; a broken `read_file` does. No callback or tool hook can repair it (both closed
    registries), so only fewer/shorter calls help.
  - **Prompt rules do not change behaviour; tool output does.** Three new rules (show.py only for
    2+ items, a recovery hint, `grep -n -A40 "def name"`) had zero effect in 3 runs. Change what
    the scripts print instead.
  - vLLM 0.19.1's gemma4 array parser can loop forever on an undelimited element holding `]`
    (read in the source, never reproduced); the prompt's "type names without brackets" guards it.
- **k20 (58122978) FAILED with a notebook timeout** at the same 7,5 / 33 budget k19 finished
  with - most likely a vLLM freeze from its list-form args. **k21 submitted 2026-11-09 as
  58153914** (b200dcf, 7,5 min / 33 calls), the baseline on main; package notebook
  `kaggle/package/k21-package.ipynb`. Lab: 5/12 random tasks vs 6/12 for k12-k14, the one loss
  an install-call slip loop (since fixed by a recovery line); 4,7 min per task measured.
  - **The vLLM freeze is real:** fastapi_14616 (`Json[list[str]]` in the issue) froze the
    server in 3 of 4 list-form runs; requests_6592 showed the model writes bare array elements.
    The scorer health-checks vLLM only at startup, so a freeze zeroes every later task.
  - **Only one skill call:** `run_skill_script(... scripts/install.py)` with no args copies the
    scripts to `$TMPDIR/rt` and `/tmp/rt`; everything else is `python /tmp/rt/<script>` through
    `run_command` (2927 run_command calls with a .py path, 0 slips). The sandbox rewrites `/tmp`
    only in COMMAND STRINGS and exports the real target as TMPDIR (`subprocess.py:442`) - paths
    inside Python code are not rewritten. Same sandbox in the scorer.
  - **probe.py** prints runtime values (objects two levels deep) at FILE:LINE while a repro runs.
    It made fastapi_14616 solvable (0/10 before, solved in lab try 8). show.py takes bare names,
    `def NAME` and `file.py:NAME` and prints the definition.
  - **Failed in the lab:** an edit nudge in tool output (ignored) and a refusal gate (bypassed
    with grep/read_file; cost httpx_3672). A before/after prompt rule: no effect.
  - **Open:** the 33-call cap ended 4 of 5 lab runs with clock left; 11 % of edit_file calls fail
    on old_string; the harness compacts history every 5 events past ~14k tokens, so the model
    re-reads. `scripts/make_lab_hotfix.py NAME` updates a running lab session in one cell.
- **k21 scored 0.15 (9 of 58) within 12 h** - the freeze fix worked; since k11 every score is 8-10
  of 58, inside the noise of one submission. **k22 submitted 2026-11-10 as 58193013** (e12cbe3 on
  branch k22): dbbbc50 + 8 min instead of 7,5, calls 33 (Vangelis's call; if it fails 12 h, back
  to 7,5). The escape warning from branch e4b is NOT in k22.
- **k22 (58193013, 8 min / 33) FAILED the 12 h limit** - 8 min has now failed three times (k15, k18,
  k22); never again. **k23 submitted 2026-11-11 as 58228449** (61eb0c8, branch `k23`) at 7,5 min / 33.
  **k23 scored 0.08 (5 of 58)**, down from k21's 9: three changes stacked (k22's scripts, ready.py,
  thinking 8192). Suspect: ready.py's REGRESSIONS verdict - in 16/129 public tasks the hidden tests
  rewrite an existing assertion, so a correct fix fails a visible test and the agent is told to fix it.
  LATER (2026-11-14): k24 = k16 + the same 16384 / 8192 also scored 0.08 - the output cap bug (see
  'Current state') explains at least part of k23's drop, so ready.py is not convicted. k22 + thinking 8192 / output 16384 + `ready.py`: the pre-submit
  `git status && git diff` replaced by one call that checks compile, import, related tests vs the
  original code (re-running the agent's own baseline.py targets) and prints a naive Bayes estimate
  from `ready_model.json` (analysis section 7, AUC 0.78). Also fixes a baseline.py stale-.pyc bug
  (same-size edit + stash in the same second -> the original run imported the edited bytecode; in
  k22 too). `scripts/check_ready_e2e.py` (WSL) tests 8 scenarios, all pass. Verified in the real
  harness sandbox 2026-11-10 (E4B lab, fastapi_15588: ready.py ran, tests recorded via stash, VERDICT READY).
- **k22 = branch `k22` (dbbbc50 + e12cbe3).**
  k21 + `replace.py` (replace lines by number from a quoted heredoc - no old_string; `--sub
  "old" "new"` changes a fragment inside given lines; compile check with refusal, `--undo`,
  `--delete`), repro commands piped through `tail -40` (the harness keeps the FIRST 5000 chars,
  so a long traceback lost its error), and baseline.py suggesting real test files for a missing
  path. Lab fastapi_15588: the model used replace.py after one failed edit_file and finished in
  31 calls (k21: 18 calls lost to a docstring with a backslash). Tool results reach the model as
  escaped text, so every backslash shows doubled - `--sub` lets it avoid retyping them.
  `kaggle/lab/hotfix_k22.py` (git-ignored, regenerate with make_lab_hotfix.py) loads it into a lab.
- **Tasks whose issue contradicts the hidden test (no agent can follow the issue and pass):**
  fastapi_14479 (message wording changed), fastapi_13713 (`external_docs` renamed to
  `openapi_external_docs`), fastapi_15588 (message 'must be a single line' never stated).
  Requirement only in a link: rich_3470, rich_3535 (box-drawing range), fastapi_14246.
- **GPU quota for the week is used up (2026-11-09); probably back on Saturday 2026-11-14.**

## Small Model Prize (found 2026-11-09)
- $10,000 to the single highest private-score submission whose base model is **Gemma E2B or
  E4B** (not 12b). It must be one of the team's TWO final selected submissions; LoRA allowed;
  same deadlines; the entry still counts on the main board. Public standings:
  `ryanholbrook/gemma-4-developer-agent-small-model-leaderboard` - on 2026-11-09 the top was
  0.12 (7 of 58), 15 teams at 0.10, 791 teams.
- Cost: one of the two final picks, and every small-model submission uses the daily slot.
- Plan: same repo, a `submission_small/` folder from k22 (own agent.yaml model, budget,
  sampling), skill scripts copied from `submission/` at build time so fixes reach both. First a
  test submission of the k22 agent on E4B to see where it lands, then decide.
- **Local lab on the laptop (RTX 5070 Ti Laptop, 12 GB) - in progress 2026-11-09:**
  - WSL2 2.7.8, **Ubuntu-24.04** set as the default distribution (docker-desktop also exists, leave
    it). Windows driver 610.47 / CUDA 13.3; the GPU is visible inside WSL. Never install an
    NVIDIA driver inside Ubuntu.
  - Work only under the Linux home, not /mnt/c (slow). `~/gemma-lab/.venv` (Python 3.12.3) has
    **vllm 0.19.1** (same as Kaggle) with torch 2.10.0+cu128; `sm_120` (Blackwell) is in the arch
    list and `torch.cuda.is_available()` is True.
  - E4B weights downloading to `~/models/e4b` (2026-11-09, 6,77 GB).
  - **Runbook: `docs/local_lab.md`.** `scripts/local_lab_setup.py` (run in WSL with the lab venv)
    recreates Kaggle's `/kaggle/input` layout (competition files without snapshots/graphs/
    embeddings, the two scorer-sandbox datasets, per-task snapshots on demand, model symlink) and
    installs the harness at the wheelhouse versions. `build_notebook.py` / `build_lab_notebook.py`
    take `--local` (notebook to `local/`, results to `runs/<name>/`) and `--model e4b|e2b|12b|31b`.
    **Works end to end (2026-11-09):** E4B weights 9,21 GiB, KV cache 1,23 GiB at
    `--gpu-memory-utilization 0.90` with image/audio limit 0 (2,05x a 32768-token context).
    Pitfalls found and fixed in the setup: `"video": 0` switches vLLM to text-only mode, which fails
    for Gemma 4; delete `~/.cache/vllm/torch_compile_cache` after changing those flags;
    starlette 1.x + prometheus-fastapi-instrumentator 8.x must be restored after google-adk
    (which pins starlette<1); litellm must be 1.105.7 (1.106+ needs mcp 2.x, adk pins mcp<2).
    UI: Jupyter Lab in the browser (`jupyter lab --no-browser --port 8888`), not VS Code.
    Long runs: `jupyter nbconvert --execute` in tmux; Ctrl+C does not stop it - kill with
    `pkill -9 -f '[n]bconvert'; pkill -9 -f '[v]llm'` (bracketed so pkill does not match itself).
  - **E4B results (rows "e4b lab", "e4b smoke7" in docs/experiments.md on branch e4b):**
    fastapi_15588 0/3 (unsolvable wording), smoke 0/7 on the first 7 fastapi tasks of
    eval_subset.json where 31B solved 3/7. E4B finds files fine but writes broken code (5/7 patches
    break the import) and does not recover even when baseline.py reports the error; 2/3 runs wrote
    `"\\n"` for `"\n"`. Branch e4b has a baseline.py escape warning for that (not in k22/main:
    31B made the mistake in 0 of 245 patches). **Next: LoRA for E4B** (small enough for QLoRA on
    the 12 GB laptop), or first one real E4B submission from branch e4b to see the public score.
  - Snapshots are one `.tgz` per task, 0,1-0,4 GB each (the 20-task subset: 3,2 GB).
- **Branch `e4b`** = main with `model: gemma-4-e4b-it-qat-w4a16-ct` (since 2026-11-15; before that
  k22 + the escape warning, now tag `archive/e4b`). Submit the small-model agent from there.
  Small-model entries are found by Kaggle from the declared model (the leaderboard notebook only
  shows a CSV that `ryanholbrook/gemma-4-small-model-data` produces); nothing to tag. Selecting
  it as one of the two finals is manual at the end.
- `kaggle.exe` is blocked by Windows Smart App Control since 2026-11-09: use `python -m kaggle`.

## Agreed way of working
1. Edit locally in VS Code, keep everything in git, build with `python scripts/build_submission.py`.
2. Test on 10-20 public tasks in a Kaggle notebook attached to the competition (4xL4, reportedly
   double GPU quota, no internet). Push with `kaggle kernels push`.
3. Submit the best candidate once a day:
   `kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "<message>"`
4. Change one thing at a time and log it in `docs/experiments.md` (one public task is about 0.017,
   so differences under about 0.02 are noise).

## Next steps
- **DONE 2026-10-31: the scorer-like sandbox.** `scripts/scorer_sandbox.py` (method from
  `zbigniewkirchner/gemma-4-agent-do-gold-patches-pass-locally`, adapted to our Python 3.12
  image by rebuilding each sandbox venv on the dataset's standalone 3.13). The CPU gold check
  (`scripts/build_gold_notebook.py`, kaggle/gold/, 44 min, no GPU quota) graded **127/129** gold
  patches, identical to the reference task by task; fastapi 66/67, was 10/67. The eval notebook
  uses it by default (`--plain-sandbox` for the old one). Every local result before this date was
  measured in the broken sandbox.
- `scripts/show_task.py <id>` prints a task's issue, gold patch, hidden tests and every local
  run of it.
- Next: k11 unchanged on `kaggle/eval_subset_45.json` (fastapi 23, rich 17, requests 4, httpx 1),
  then classify every failure (wrong file / right file wrong fix / no edit or clock / regression).
- Next prompt candidate: cut the locate phase so the whole job fits in about 28 calls with
  thinking on. Compare against the UNMODIFIED verracodeguacas Budget-Fit bundle, which averages
  10,0 of 58 over ten draws, not against our own earlier runs.
- **Never compare configs under a cap one of them cannot fit.** That is the k9 mistake. If an
  arm times out on more than a couple of tasks, its rate is a measurement of the cap.
- Our 20-task eval cannot resolve a gap under 3-4 tasks, and one public score has a 95 % band of
  about +/-0,09. Both numbers are larger than any single change we have made so far.
- Endgame: the two final picks should be genuinely different agents, not near-copies. An
  unrelated agent two tasks lower on public adds more expected private value than a tie with
  our best. Track how many of the 129 dev tasks our two best agents disagree on.
- Consider the read-only code_analyzer sub-agent as an agent_tool with skip_summarization, like
  the organisers' sample, to keep exploration out of the root agent's context.
- Fine-tuning (LoRA) is a later phase and needs a much larger GPU than the laptop has.

## Preferences
- Give complete implementations, not snippets.
- German locale for decimals in prose (4,5 not 4.5); files keep normal syntax.

## Reference
- https://github.com/bansal1600/kaggle-finetune-gemma (source of the original digest)
- Public notebooks worth re-reading, pullable with
  `.venv/Scripts/kaggle.exe kernels pull <ref> -p <dir>`:
  - `honghanhhh/gemma-4-baseline-lb-0-24` - the LB 0.24 bundle, published inline
  - `flexonafft/gemma-4-budget-aware-coding-agent-v2` - the 0.22 config it forks
  - `hitarthjain0/gemma-4-agent-what-took-lb-0-12-0-24` - carries the 129-task ablation
  - `dariushafshar/gemma-4-lb-58-tasks-bronze-is-a-124-team-tie` - 58 tasks, noise, selection
- `.venv/Scripts/kaggle.exe competitions leaderboard -c gemma-4-developer-agent -s` reads the board
