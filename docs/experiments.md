# Experiment log

One row per submission. Change ONE thing at a time; one public task is about 0.017, so
differences under about 0.02 are noise.

| Date | Version | What changed | Public score | Run time | Notes |
|------|---------|--------------|--------------|----------|-------|
| 2026-10-25 | v1 | Baseline: single agent, thinking off, 4096 output cap, 4.5 min / 40 tool calls per task | pending | | submission 57636617 still pending; local eval 2/20 = 0.100 on 31B, 13/20 hit the 4.5 min timeout |
| 2026-10-26 | v2 | Command timeout 180 s -> 60 s (one slow command could eat 2/3 of the session; v1 traces showed single steps of 189/120/101 s) | | | local eval running |
| 2026-10-26 | v3 | Prompt rewrite: planning turn, batched grep + symbol search + graph ladder capped at ~8 turns, fix-before-verify, scratch only in /tmp, no-empty-patch rule, convention-matching when terse, measured priors (70% one file / ~12 lines / issue names location 16% of the time) | | | local eval running |
