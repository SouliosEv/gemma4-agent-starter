# Experiment log

One row per config. The version number matches the Kaggle notebook version that evaluated it,
so the two never have to be mapped by hand - a config that is never evaluated gets no row.
One public task in our 20-task eval is 0.05, and two runs of near-identical configs differed by
two tasks, so treat anything under three tasks as noise.

**The local eval over-predicts.** k3 scored 2/20 = 0.100 locally and 0.05 on the public
leaderboard - half. Our subset is fastapi/rich-heavy; the hidden tasks are other private repos.
Read a local rate as roughly double the public one until more points say otherwise.

**Public scores are quantised at 1/60.** The public set is about 60 tasks, so one task is 0.017:
v1 scored 0.05 = 3 solved, k7 scored 0.03 = 2 solved. Those two differ by a single task and are
indistinguishable. With 1 submission per day and about 20 h of latency, the leaderboard cannot
A/B anything we are currently changing. Treat it as a sanity check, not a measurement.

**k3-k8 never ran with thinking off, and that is probably the whole story.** Found 2026-10-27.
`submission/configs/sampling.yaml` said `thinking_config: {include_thoughts: false}` with no
`thinking_budget`, which we read as "thinking disabled". It is not:
`adk_submission.limits.GenerationConstraints.validate_config` fills a missing budget from the
organisers' defaults, so the config resolved to `max_output_tokens: 4096` **plus**
`thinking_budget: 4096` - the whole output cap nominally reserved for thinking. Worse,
`adk_submission/resolvers/generation.py` strips that reasoning out of the reply (line 319-327,
and drops the response entirely if it was only thinking) and deletes it from the message history
on every later request (line 274-276). So for five configs the agent reasoned on every step and
lost the reasoning immediately. That is a far better explanation of the symptoms than any prompt
wording: it cannot hold a plan, it repeats reads (18 exact `read_file` repeats in k8), it never
commits to an edit, and in k5 it replied with plans and no tool call. Check the resolved config
with `python scripts/resolve_sampling.py`; to really disable thinking you must write
`thinking_budget: 0`.

**A numeric call plan cannot be followed (verified 2026-10-28).** `tool_calls_used` lives
only in the harness; no tool result carries it, and events compaction at 14336 tokens removes the
history the agent would have to count back through. `swegemma/tools/execution.py:128` shows the
single way the model can learn its own call number: spend a `get_status` call. k9 arm D added a
prompt rule to do exactly that and scored 4/20, byte-identical to arm B without it. So every
"by call 12" instruction we shipped in k10 was read as a vague "soon". k11 states the budget in
the one unit the agent can actually observe - the clock, which `get_status` also reports.

**Arm C scored 0.01, and that retired our local eval as a config ranker (2026-10-28).**
Local said C was our best config at 5/20; the public set said it was our worst at 1 of 58. The
public history now matches the external 129-task ablation exactly: k3 thinking on but stripped,
180 s commands, 0.05; k7 same with 60 s commands, 0.03; arm C thinking genuinely off, 60 s,
**0.01**. Two lessons. A local gain measured under a cap one arm cannot fit is not a gain, and a
14 or 20 task subset whose fastapi half cannot pass at all (gold patch passes 10 of 67 under
sandbox='subprocess') cannot rank configs. Trust the published 129-task ablation over our subset
until the scorer-like sandbox is rebuilt.

**Scorer-like sandbox validated (2026-10-31): 127/129 gold patches pass.** Every local number
before this date came from the plain `sandbox='subprocess'`, where the gold patch passes on only
52 of 129 tasks (fastapi 10 of 67), so a local fastapi "fail" said nothing about the agent - for
example k7 edited the gold file of fastapi_14430 and was marked failed in a sandbox where the gold
patch fails too. The CPU gold check grades every public gold patch in the new sandbox and agrees
with the reference notebook on all 129; the two failures (rich_3486, fastapi_14186) require tests
whose skip conditions exclude each other. Output in runs/gold_v1/.

**k11 smoke run (2026-10-29, 5 tasks, ~1 h quota): the skill works in the harness, and the run
found three defects.** 3/5 resolved: rich_3905 and rich_2725 kept from k10, rich_3063 gained
(k10 lost it at 28 calls); requests_7309 and rich_3296 lost as in k10, rich_3296 by the 6 min
clock with no edit. A smoke test, not a score. `locate.py` ran in under 0.4 s and ranked the gold
file first in 4/4 calls; `baseline.py` ran the grader's command and correctly marked a
pre-existing requests failure. Defects, all fixed before submission: (1) `write_file` to /tmp is
refused in 5/5 tasks - `swegemma/tools/workspace.py:41` confines read/write/edit_file to
/workspace in the scorer too - so the prompt now says /tmp files go through a heredoc; (2) both
baselines were recorded AFTER the first edit, which would label the agent's own regressions "not
yours" - `baseline.py` now stashes tracked edits for the recording run, restores them, and
compares in the same call; (3) 2/5 first `locate.py` calls were malformed (no skill_name/file_path,
args like `'">"'`), apparently copied from the `"<message ...>"` placeholder - placeholders now
have no angle brackets and `locate.py` strips stray quotes and splits packed arguments. Also
fixed for local runs only: the subprocess sandbox has no /workspace, so the scripts fall back to
PWD. Output in runs/k11_smoke/ (git-ignored).

**k10 local run: the verification graft worked, the call budget did not stretch to it.** pytest
or unittest appears in 14/14 traces, against 1/20 for arm C - the Budget-Fit rules do make it
verify. But thinking costs 14.8 s per tool call against arm C's 3.7 s, 7 of 14 tasks used all 28
calls, and all three tasks C solved that k10 lost died at exactly 28 calls where C had used
34-38. Both k10 wins were cheap: rich_2725 189 s / 11 calls, rich_3905 87 s / 12 calls. No task
that ran past 360 s resolved, at any cap. The lesson for the next prompt is economy, not reach:
with thinking on you get about 28 productive calls and nothing beyond the point of insight pays.
Our locate phase (taxonomy, ranking grep, three read regions) is what has to get cheaper.

**k9 was measured correctly and interpreted wrongly (corrected 2026-10-28).** The four-arm run
is sound as data: at a 4.5 min cap, thinking genuinely off beats both thinking-on arms. The error
was reading that as "thinking is not worth its cost". The thinking arms timed out on 14 and 12 of
20 tasks and the no-thinking arm on 0, so what k9 actually measured is *which config survives a
4.5 minute clock*. A public one-change-at-a-time ablation over all 129 tasks (discussion 746250)
ranks the same three conditions the other way round: thinking on with summaries kept 48/129,
summaries stripped 35, thinking disabled 23. Thinking needs the 8 min budget; the two config files
only make sense together, and we had changed one without the other. Submission 57710940 (arm C)
is therefore our weakest config, not our best.

**Public scores are in 58ths, not 60ths.** The board truncates to two decimals, and 58 is the only
public task count that reproduces the ten distinct scores on it (dariushafshar's analysis). One task
is 0.0172: our 0.05 is 3 tasks, k7's 0.03 is 2, and the 0.24 at the top is 14. Re-submitting
identical files varies by about 1.4-1.8 tasks, so the gap to the top is real and large.

**k9 settled the thinking question, and the answer was not the one expected.** Four arms, same
20 tasks, one session. Fixing the broken config helped whichever way it was fixed (B +1 task,
C +2, no losses), but turning thinking genuinely OFF beat keeping it: C solved 5/20 with 0
timeouts and a 97 s median, against A's 3/20 with 12 timeouts and a 274 s median. The cost of
the bug was never that thinking was enabled - it was that the model paid for thinking on every
step and had it deleted before the next one. Removing the cost bought more than preserving the
benefit. The strategic consequence is headroom: 120 hidden tasks at a 97 s median is about 3,2 h
against the 12 h limit, so `max_time_minutes` can rise a long way. That is the next experiment,
not another prompt.

**The honest local metric is patches touching real source, plus their conversion rate.** The
"empty patches" count misled us: in k4, 5 of the 14 non-empty patches contained only a scratch
file written into /workspace, so they were never fixes. Real source edits went 9 -> 8 -> 6 across
k4/k7/k8 while conversion went 22% -> 38% -> 50%. The prompt rewrites bought precision and cost
decisiveness, which is why the rate stayed flat.

| Version | Date | What changed | Local eval | Public score | Notes |
|---------|------|--------------|------------|--------------|-------|
| k3 | 2026-10-25 | Baseline: single agent, thinking off, 4096 output cap, 4.5 min / 40 tool calls, 180 s commands | 2/20 = 0.100 | **0.05** | submitted as 57636617, scored after ~21 h. Submissions are serialised - the API refuses a second one with 'Your team already has 1 pending submissions'. Agreed cutoff: leave it until 48 h, then reconsider. No leaderboard entry anywhere has scored since 2026-10-25 10:54, so the backlog looks global; 13/20 hit the session timeout |
| k4 | 2026-10-26 | Command timeout 180 s -> 60 s | 2/20 = 0.100 | not submitted | same rate, different tasks solved; 11/20 timed out; 13 of 14 non-empty patches contained a repro script written into /workspace |
| k5 | 2026-10-26 | Prompt rewrite: planning turn, locate ladder, fix-before-verify, /tmp scratch, no-empty-patch, measured priors | ABORTED | not submitted | removing "every reply must contain a tool call" let the agent reply with plans only; 3 such replies end a session (agent_runner.py:962). 5 of first 8 tasks submitted nothing; cancelled after 1.2 h |
| k6 | 2026-10-26 | SMOKE (2 tasks): k5 with planning folded into the first tool call, plus a six-class fix taxonomy | 1/2, 0 nudge terminations, 0 timeouts | n/a | rich_3905 resolved again; both patches touched only the correct source file - the /tmp rule removed the repro-script contamination seen in k4. 0.42 h |
| k7 | 2026-10-26 | Prompt rewrite (plan in first tool call, locate ladder, fix-before-verify, /tmp scratch, taxonomy), full 20-task subset | 3/20 = 0.150 | **0.03** | 80.1 min, 2.92 h quota. Scratch-file patches 13 -> 4 and 0 nudge terminations, but empty patches 6 -> 10 and localisation unchanged (8/20 touched a gold file). 11 timeouts, 1 turns-budget. +1 task is inside the +-2 noise band |
| k8 | 2026-10-26 | Edit after at most four information-gathering calls (turn counting is unobservable to the model); no repeated commands; one pytest attempt only - fastapi's test suite cannot run in the sandbox because dirty_equals, inline_snapshot, trio and coverage are not among the 124 shipped wheels; copy surrounding conventions because the deciding test is never visible | 3/20 = 0.150 | not submitted | 13/20 timed out. Scratch contamination 4 -> 0, but patches touching real source 8 -> 6; conversion of a real edit into a resolved task 38% -> 50%. The four-lookup rule was obeyed in 2 of 7 editing tasks (median first edit at lookup 7) - a count the model cannot perform. get_status was never called in k7 or k8 (40 task-runs) and is not mentioned in the prompt |
| k9 | 2026-10-27 | **Four arms in one session on the same 20 tasks, so the comparison is paired and the vLLM startup is paid once.** A_current = exactly what k7/k8 ran (out 4096, thinking_budget 4096 implicit, thoughts stripped), re-measured to control for run-to-run variance. B_think_on = the organisers' default shape (out 16384, budget 4096, `include_thoughts: true`, so the reasoning survives into the history). C_think_off = `thinking_budget: 0` - what we believed k3-k8 were doing. D_k9_think_on = B plus a prompt whose stopping rules read `get_status` (free, `count_tool_call=False`, returns `time_seconds_remaining` and `patch_size`) instead of asking the model to count its own lookups, which it cannot do: the four-lookup rule was obeyed in 2 of 7 editing tasks, and `get_status` was called 0 times in 40 task-runs because the prompt never mentioned it | A 3/20, B 4/20, **C 5/20**, D 4/20 | arm C pending (57710940) | 4 h 51 min, 9.7 h quota. **C_think_off wins on every metric and no arm lost a task A solved.** Timeouts: A 12/20, B 14/20, C **0/20**, D 13/20. Median task duration: A 274 s, B 272 s, C **97 s**, D 271 s against a 270 s budget - C never reaches the clock, the others burn it. Real source edits 8 -> 13/12/13: fixing the thinking bug restored the decisiveness that k5-k8 had lost, which was never a prompt problem. Conversion A 0.38, B 0.31, C 0.42. C makes MORE tool calls (median 34 vs 14) in a THIRD of the time, because no step spends tokens on thinking that is then discarded. B vs C says keeping the thinking budget is worth less than the steps it costs. **D == B exactly** (same 4 tasks, same 13 real edits): the `get_status` stopping rules are a null result, so the k8 prompt stays and experiments/prompts/system_k9.md is parked. C is +2 tasks over A, under the 3-task readability bar, but it wins on five independent metrics in the same direction with zero regressions, which is a coherent result rather than a lucky draw |
| k10 | 2026-10-28 | **Adopted the public LB 0.24 configuration and merged our prompt into it.** sampling.yaml: out 4096 -> 8192, thinking_budget 0 -> 4096, include_thoughts false -> **true**. eval_config.yaml: 4.5 -> 8 min, 40 -> 28 tool calls, 60 -> 240 s per command. agent.yaml: all nine tools registered (the prompt forbids the three graph tools). Prompt: their skeleton (hard limits, call plan with an edit by call 12, five-step procedure, decision rules) with our task taxonomy, vocabulary-ranking grep, empirical priors and the no-prose-replies rule grafted in. | 2/14 on kaggle/eval_subset_14.json (arm C was 5/14 on the same 14) | **0.12** (7 of 58; 57743155) | Sources: honghanhhh/gemma-4-baseline-lb-0-24 (publishes the whole zip inline, forked byte-for-byte from the 0.22 config in flexonafft/gemma-4-budget-aware-coding-agent-v2) and the ablation in Kaggle discussion 746250. **Deliberately several changes at once**, because we are 11 tasks behind a published config and our 20-task local eval cannot resolve a gap under 3-4 tasks; attribution between config and prompt comes later. build_submission.py warns that the worst case is 18 h against the 12 h limit - that warning is the bet the 0.24 bundle makes, and its author reports a scored run finished because the 28-call cap stops tasks long before the clock |
| k11 | 2026-10-29 | **Time is the only budget, and the prompt was rebuilt around locating.** eval_config.yaml: 28 -> 45 tool calls, 8 -> 6 min, timeout_seconds unchanged at 240. agent.yaml: `search_similar_code`, `get_code_neighbors` and `get_code_subgraph` **deregistered** - the harness only injects its "## Code Intelligence Tools" section when they are registered (agent_runner.py:456-466), so registering them cost about 1900 chars per request (three tool declarations + the injected section + the ban line) to advertise tools the prompt then forbade. Prompt, removed: the numeric CALL PLAN; the "verify in at most 2 calls" limit; the "three prose replies end the session" bullet (false - it is four, the harness nudges three times first, and the tree is graded either way); the six-class task taxonomy as a classification step. Prompt, added: Locate is now an explicit priority ladder - P1 `git blame -L` on the suspect lines, P2 run the issue's reproduction, P3 grep the quoted error literal then fall back to the vocabulary-ranking grep, P4 read the region **and the module's test file** - followed by a baseline gate that runs that test file once before editing. Step 4 now compares each failure against that baseline instead of guessing what is pre-existing. 10908 -> 5456 chars. Plus the repo-tools skill (locate.py, baseline.py) and VERIFY rewritten as two checks: regressions against a baseline of the whole test file, and an issue check written in /tmp. | smoke 3/5 (k10 2/5 on the same tasks) | **0.15** (9 of 58; 57781173). +2 tasks over k10, inside the ~2,2-task spread of a difference between two single scores | Attribution note: the budget change is ours and measured-adjacent (k10 showed the CALL cap, not the clock, was the binding limit: 7 of 14 tasks ended at 26-28 calls, only 4 reached the 8 min wall, and all three tasks arm C solved that k10 lost died at exactly 28 calls). The prompt changes are REASONED, NOT MEASURED. The two that fix an actual defect rather than trimming words: the old "ignore pre-existing failures" rule was unusable because nothing ever told the agent what was pre-existing, and the module's test file is the nearest visible proxy for the hidden test's fixtures and assertion style. The taxonomy was cut because it demanded a six-way classification before the agent had seen any code; its three real location priors (missing sibling check, boundary, `_compat/`) survive as one line. Caveat recorded deliberately: these came from Claude's own debugging practice, which runs on a far larger model with a far larger budget, so transfer to a 31B model with ~24 calls is unproven |
| k12 | 2026-10-31 | **Built, not evaluated.** (1) Budget 7,5 min / 39 calls (k11: 6 / 45, bundle: 8 / 28): the clock close to the bundle's, the call cap kept above 28 so a near-solve is not cut by the count (rich_2725 solved at 29 calls in the k11 smoke run). Accepted risk: the k10-based projection for 8 / 45 was ~13,4 h against 12 h and 7,5 / 39 is unmeasured; project from the 50-task run before submitting and fall back to 28 calls above ~11 h. (2) locate.py follows `#N` / PR and issue links from the issue to their commit in the local history (files, functions, tests it wrote) and ranks those files: it puts the gold file first in 3 public tasks that ranked it outside the top 3 (fastapi_14430, 14356, 13537), 7 of 128 tasks cite such a PR. (3) Bug fix: k11's quote cleaning destroyed quoted messages like `('', '' ,'')` and `{"a": ["b", "c"]}`, which left `--literal` without a value; argparse exited 2 and the script printed nothing (2 of 128 tasks in the term-extractor eval). Values after `--literal` are now passed through and a bad call prints a usage hint. Regression eval back to cadec31 exactly: top-1 38 %, top-3 67 %. (4) Prompt: pass every `#number` and PR/issue link to locate.py; budget wording no longer claims the clock always binds. | **26/50 local** (fastapi 20/40, rich 3/7, requests 3/3) on kaggle/eval_subset_fastapi50.json in the scorer-like sandbox. Failures: right file + wrong fix 12, no edit 8 (5 out of calls, 3 out of clock), right file + clock 2, wrong file 2. Mean task 332 s, median 333 s; 6 hit the 7,5 min clock, 16 hit 39 calls. locate.py first call in 30/50; PR refs passed 0 times although 31 of the 50 issues cite one; 10 malformed skill calls in 9 tasks (skill_name/file_path dropped, `">` prefix). No k11 run on the same tasks, so the gain is not attributable | submitted 2026-10-31 as 57833047: **COMPLETE with no score** (API gives no error text; most likely the 12 h limit - the 50-task run projected ~11,1 h, 332 s per task, setup ~5 s and local grading ~3 s per task, so the real scorer adds more per task than our sandbox) | Several changes at once, by design: the 50-task run is a diagnosis, not an A/B. |
| k13 | 2026-11-01 | **In progress, prompt only so far.** From the k12 50-task run: (1) the agent looped on `submit_patch` in 7 of 50 tasks (19-68 calls each; two ended on the 80-turn limit) because the harness ends a task only on a plain-text reply after a submit (agent_runner.py:854-864) - the SUBMIT section now says call it once, then reply with one sentence and no tool call. (2) PR references were passed to locate.py 0 times although 31 of 50 issues cite one - the instruction is now its own short rule. The issue text never reaches the sandbox (agent_runner.py:379 puts it only in the prompt), so locate.py cannot find references itself. (3) Backtick rule in the first paragraph: fastapi_14964 had the right logic but wrote the issue's markdown backticks into the warning (`` `UJSONResponse` is deprecated``), which the test's `match="UJSONResponse is deprecated"` does not match. (4) Test-file rule extended: the task text is the fix's PR description (all 129 public ids are PR numbers; 29 of 129 talk about adding or updating tests); in fastapi_14479 the agent had the right fix at call 6 and spent 34 more calls trying to add the tests the description mentions. Prompt 5858 -> 6372 chars. (5) Budget back to 6 min / 39 calls after k12 failed: re-clipping the k12 run to 6 min gives ~303 s per task (~10,1 h, ~58 min less than k12); only 2 of its 26 solved tasks made their last edit after 360 s (fastapi_14356 428 s, fastapi_14459 423 s), the same 2 that 6,5 min would lose. | **25/50** (eval v13, 7,5 min / 39; k12 26/50 on the same tasks). Rules worked mechanically: submit_patch calls 317 -> 42, tasks with repeated submits 10 -> 1, turn-limit endings 2 -> 0, test-file edits 3 -> 1, PR refs passed 0 -> 1; malformed skill calls 10 -> 9. Flips vs k12: lost fastapi_14459 and fastapi_14419 (both read until the budget ran out, no edit), gained rich_3063 - variance, no rule caused it. Mean 335 s per task (11,2 h for 120) | never submitted at 7,5 min: renamed - the 6 min build of this prompt that went in on 2026-11-01 is **k14** | Malformed skill calls (10 in 50 tasks, ~0,2 calls per task) left alone: small and no clear cause |
| k14 | 2026-11-01 | **k13's prompt at 6 min / 39 calls** (k13 was 7,5 / 39), after k12 at 7,5 min came back COMPLETE with no score, most likely the 12 h limit. Only eval_config.yaml changed. | **21/50** (eval v14, same 50 tasks; k13 25, k12 26). First 26 tasks 12, last 24 9. Mean 310 s per task (10,3 h for 120), only ~15 min less than 7,5 min over 50 tasks. **20 of 50 tasks ran out the clock** (k13 9, k12 6) at the same ~10 s per call - the agent is told 6 min but never checks the time (get_status 0 times in 50 tasks). Failures: 10 never edited the source, 17 right file wrong fix (9 cut off while iterating), 2 wrong file. First real edit by 240 s: 19/32 solved; after 240 s or never: 2/18. 10 failed clock tasks had used <= 28 calls (rich_3063 12, fastapi_14448 10), i.e. they needed minutes, not calls. Of the 4 tasks k13 solved and k14 lost, 3 had k13's last edit before 6 min - a different path, not a longer one. Re-clipping k12/k13 to 6 / 39 predicted ~23/50; the real clock costs more because the agent does not adapt. | submitted 2026-11-01 as a9bed0b: **0.13 (8 of 58)** - fits 12 h; one task below k11 (0.15), within noise | Per task ~7 greps and ~10 reads even after locate.py; some failed tasks re-ran their reproduction 8-11 times without editing (rich_3938, fastapi_5077, fastapi_14297). Prompt candidates for when there is quota: get_status time check before the first edit, max two reproduction runs before editing, grep only what locate.py did not find |
| k15 | 2026-11-02 | **Budget only: 8 min / 28 calls** (k14: 6 / 39), prompt and skill unchanged from k14. The budget the public 0.24 bundle scores with. Aimed at k14's clock-bound tasks that needed minutes, not calls; the soft call cap ends stuck tasks early with the patch still graded. | not run locally (GPU quota ~2 h until the weekly reset). Re-clipping k12/k13 projects ~9,4 h for 120 tasks and ~45/100 vs ~46/100 for 6 / 39 - but that simulation overrated 6 / 39 (predicted ~23/50, got 21) | submitted 2026-11-02, pending | About 6 of 51 solved k12/k13 runs needed more than 28 calls (~3 per 50 at risk) |
| k16 | 2026-11-03 | **Prompt only, on k15's 8 min / 28 calls: cut the post-fix test tail, scratch files in `build/`.** (1) BUDGET: after the edit run the issue check and baseline.py; the first time both pass, submit; on a failure fix and recheck at most two more rounds. From k12-k14 (150 runs): of 72 solved runs only 3 were rescued by a failing check, each by the FIRST check after the edit; 44 had one edit that later checks only confirmed; 7 solved runs ended on a failing own check (2 false alarms: fastapi_14360, requests_7309). (2) Scratch files in `build/` with write_file/edit_file instead of /tmp heredocs: the harness puts `build/` in .git/info/exclude (container_setup.py:498), so they never enter the patch (checked with git add -N + git diff). 147 write_file calls to /tmp were refused in k12-k14 (~1 per task, 3725 s), although the prompt forbade them. Call audit (4423 calls): one call costs ~10,2 s, of which the tool is 0,3 s; read_file 36 % of calls, grep 24 %; 400 re-reads, 297 of them after a context compaction (~1,6 per task); 451 read_file calls without a range (lines 1-150). Read-range rule deferred. | smoke run on 4 tasks (eval_subset_smoke4: fastapi_14246, fastapi_14986 unsolved in k12-k14; fastapi_14430, fastapi_13537 solved in k14) | not submitted | |
