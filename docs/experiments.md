# Experiment log

One row per config. The version number matches the Kaggle notebook version that evaluated it,
so the two never have to be mapped by hand - a config that is never evaluated gets no row.
One public task in our 20-task eval is 0.05, and two runs of near-identical configs differed by
two tasks, so treat anything under three tasks as noise.

**The local eval over-predicts.** k3 scored 2/20 = 0.100 locally and 0.05 on the public
leaderboard - half. Our subset is fastapi/rich-heavy; the hidden tasks are other private repos.
Read a local rate as roughly double the public one until more points say otherwise.

| Version | Date | What changed | Local eval | Public score | Notes |
|---------|------|--------------|------------|--------------|-------|
| k3 | 2026-10-25 | Baseline: single agent, thinking off, 4096 output cap, 4.5 min / 40 tool calls, 180 s commands | 2/20 = 0.100 | **0.05** | submitted as 57636617, scored after ~21 h. Submissions are serialised - the API refuses a second one with 'Your team already has 1 pending submissions'. Agreed cutoff: leave it until 48 h, then reconsider. No leaderboard entry anywhere has scored since 2026-10-25 10:54, so the backlog looks global; 13/20 hit the session timeout |
| k4 | 2026-10-26 | Command timeout 180 s -> 60 s | 2/20 = 0.100 | not submitted | same rate, different tasks solved; 11/20 timed out; 13 of 14 non-empty patches contained a repro script written into /workspace |
| k5 | 2026-10-26 | Prompt rewrite: planning turn, locate ladder, fix-before-verify, /tmp scratch, no-empty-patch, measured priors | ABORTED | not submitted | removing "every reply must contain a tool call" let the agent reply with plans only; 3 such replies end a session (agent_runner.py:962). 5 of first 8 tasks submitted nothing; cancelled after 1.2 h |
| k6 | 2026-10-26 | SMOKE (2 tasks): k5 with planning folded into the first tool call, plus a six-class fix taxonomy | 1/2, 0 nudge terminations, 0 timeouts | n/a | rich_3905 resolved again; both patches touched only the correct source file - the /tmp rule removed the repro-script contamination seen in k4. 0.42 h |
| k7 | 2026-10-26 | Prompt rewrite (plan in first tool call, locate ladder, fix-before-verify, /tmp scratch, taxonomy), full 20-task subset | 3/20 = 0.150 | pending (57669318) | 80.1 min, 2.92 h quota. Scratch-file patches 13 -> 4 and 0 nudge terminations, but empty patches 6 -> 10 and localisation unchanged (8/20 touched a gold file). 11 timeouts, 1 turns-budget. +1 task is inside the +-2 noise band |
| k8 | 2026-10-26 | Edit after at most four information-gathering calls (turn counting is unobservable to the model); no repeated commands; one pytest attempt only - fastapi's test suite cannot run in the sandbox because dirty_equals, inline_snapshot, trio and coverage are not among the 124 shipped wheels; copy surrounding conventions because the deciding test is never visible | | | running |
