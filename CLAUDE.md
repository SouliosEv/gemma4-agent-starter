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
- `submission/eval_config.yaml` - per-task budgets: 4.5 min, 40 tool calls, 80 turns, 180 s/command
- `submission/configs/sampling.yaml` - temperature 0.2, top_p 0.95, top_k 40, 4096 output tokens,
  thinking off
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
- `data/` (git-ignored) - local copy of HARNESS_README.md, tasks.jsonl and the sample submission
- `vendor/wheels/` (git-ignored) - the ADK/swegemma wheels from the Kaggle wheelhouse dataset

## Status (2026-10-27)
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
- **k9 settled it (2026-10-27, four arms on the same 20 tasks, 4 h 51 min, 9,7 h quota):**
  A = what k3-k8 really ran 3/20, 12/20 timed out, median 274 s. B = thinking on and kept
  4/20, 14 timed out, 272 s. **C = thinking genuinely off 5/20, 0 timed out, median 97 s.**
  D = B plus the get_status prompt 4/20 - identical to B, so that prompt idea is a null result.
  No arm lost a task A solved. Real source edits 8 -> 12/13: the decisiveness k5-k8 lost was
  the config, not the prompt. `submission/configs/sampling.yaml` is now C
  (`thinking_budget: 0`, out 4096).
- NOT yet done: nothing submitted since k7, so the board still shows the broken config.
- GPU quota: 4,32 h of 30 h left, refreshes 2026-10-31. Budget about 2,4 h per arm per 20 tasks.

## Agreed way of working
1. Edit locally in VS Code, keep everything in git, build with `python scripts/build_submission.py`.
2. Test on 10-20 public tasks in a Kaggle notebook attached to the competition (4xL4, reportedly
   double GPU quota, no internet). Push with `kaggle kernels push`.
3. Submit the best candidate once a day:
   `kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "<message>"`
4. Change one thing at a time and log it in `docs/experiments.md` (one public task is about 0.017,
   so differences under about 0.02 are noise).

## Next steps
- Submit arm C. It will be the first submission not affected by the thinking bug, and the
  first real test of whether the local gain survives the hidden set.
- **Then raise `max_time_minutes`.** This is the headroom k9 opened up: C's median task is 97 s
  against a 270 s budget and it never hits the clock, so 120 hidden tasks cost about 3,2 h of
  the 12 h limit. The budget can roughly double or triple. Measure it; do not guess the value.
- Confirm on `kaggle/eval_subset_45.json` (superset of the 20, noise band 0,022 instead of 0,05)
  before reading any further single-arm change as real. Needs about 5-6 h of quota, so after the
  31 October refresh.
- Stop tuning prompt prose. Four rewrites (k5/k7/k8/k9's D arm) netted zero between them, and
  k9 showed why: the decisiveness they were trying to buy was being destroyed by the generation
  config underneath. Check `scripts/resolve_sampling.py` before blaming the prompt again.
- Consider the read-only code_analyzer sub-agent as an agent_tool with skip_summarization, like
  the organisers' sample, to keep exploration out of the root agent's context.
- Fine-tuning (LoRA) is a later phase and needs a much larger GPU than the laptop has.

## Preferences
- Give complete implementations, not snippets.
- German locale for decimals in prose (4,5 not 4.5); files keep normal syntax.

## Reference
- https://github.com/bansal1600/kaggle-finetune-gemma (source of the digest above)
