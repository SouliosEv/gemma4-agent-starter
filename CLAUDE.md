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
- `docs/competition.md` - the verified spec, read from HARNESS_README.md
- `docs/experiments.md` - one row per submission
- `data/` (git-ignored) - local copy of HARNESS_README.md, tasks.jsonl and the sample submission
- `vendor/wheels/` (git-ignored) - the ADK/swegemma wheels from the Kaggle wheelhouse dataset

## Status (2026-10-11)
- Competition joined, rules accepted, Kaggle API token installed at ~/.kaggle/access_token.
- Repo is in git and pushed to the private https://github.com/SouliosEv/gemma4-agent-starter.
- Python 3.12 venv at .venv with kaggle, google-adk 1.36.1, adk-submission 0.2.13, swegemma 0.2.11
  (installed --no-deps; torch/transformers deliberately left out, they are not needed to compile).
- v1 baseline compiles with the organisers' compiler and builds to dist/submission.zip.
- NOT yet done: submitted; scored; no notebook run on the public tasks yet.

## Agreed way of working
1. Edit locally in VS Code, keep everything in git, build with `python scripts/build_submission.py`.
2. Test on 10-20 public tasks in a Kaggle notebook attached to the competition (4xL4, reportedly
   double GPU quota, no internet). Push with `kaggle kernels push`.
3. Submit the best candidate once a day:
   `kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "<message>"`
4. Change one thing at a time and log it in `docs/experiments.md` (one public task is about 0.017,
   so differences under about 0.02 are noise).

## Next steps
- Decide v2 sampling: thinking on (sample default, 16384 cap) vs off (our v1, 4096 cap). The 4096
  cap risks truncating a large edit_file call mid-tool-call, which loses the whole call.
- Add a Kaggle notebook under `kaggle/` that runs `swegemma eval` on 10-20 public tasks
  (sandbox=subprocess, snapshots stay on Kaggle - about 25 GB).
- Consider the read-only code_analyzer sub-agent as an agent_tool with skip_summarization, like
  the organisers' sample, to keep exploration out of the root agent's context.
- Submit v1 once to get a real score on the board before changing anything.
- Fine-tuning (LoRA) is a later phase and needs a much larger GPU than the laptop has.

## Preferences
- Give complete implementations, not snippets.
- German locale for decimals in prose (4,5 not 4.5); files keep normal syntax.

## Reference
- https://github.com/bansal1600/kaggle-finetune-gemma (source of the digest above)
