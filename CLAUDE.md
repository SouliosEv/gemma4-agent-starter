# Project context: Gemma 4 Developer Agent (Kaggle)

Handoff from an earlier Claude conversation. Read this before working in the repo.

## Who and why
- Owner: Vangelis (GitHub: SouliosEv). Backend developer (Java, DevOps), CSE background with a
  thesis on Apache Spark; some earlier Kaggle/ML notebook experience.
- Goal: compete in https://www.kaggle.com/competitions/gemma-4-developer-agent
- Works in VS Code on a laptop whose GPU is too small to serve the competition model locally.

## The competition (collected 2026-10-01 from another team's public notes, NOT from the official
## pages - verify against the Kaggle Overview/Data/Rules tabs and HARNESS_README.md)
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
- Reported by other teams: prompt-only configs score 0.10-0.12 (top public 0.15 in late Sept);
  thinking off, temperature 0.15-0.2, output cap 4096-8192; about 4.5 min per task is the sweet
  spot; context overflow scores 0 for that task even after submit_patch, so keep tool output short.
- Public training data: 129 tasks (fastapi 67, rich 48, requests 13, httpx 1), mounted in
  competition notebooks at /kaggle/input/competitions/gemma-4-developer-agent/.

## What exists in this repo
- `submission/agent.yaml` - root agent (model, tools, prompt, sampling)
- `submission/eval_config.yaml` - per-task budgets: 4.5 min, 40 tool calls, 80 turns, 180 s/command
- `submission/configs/sampling.yaml` - temperature 0.2, top_p 0.95, top_k 40, 4096 output tokens,
  thinking off
- `submission/prompts/system.md` - system prompt (main lever before fine-tuning)
- `scripts/build_submission.py` - validates the rules above and builds `dist/submission.zip`
- `docs/experiments.md` - one row per submission

## Status
- v1 baseline zip builds and passes the local rule checks.
- NOT yet done: compiled with the organisers' `adk-submission` compiler; submitted; scored.
- NOT yet done: joining the competition / accepting the rules; Kaggle API token setup.

## Agreed way of working
1. Edit locally in VS Code, keep everything in git, build with `python scripts/build_submission.py`.
2. Test on 10-20 public tasks in a Kaggle notebook attached to the competition (4xL4, reportedly
   double GPU quota, no internet). Push with `kaggle kernels push`.
3. Submit the best candidate once a day:
   `kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "<message>"`
4. Change one thing at a time and log it in `docs/experiments.md` (one public task is about 0.017,
   so differences under about 0.02 are noise).

## Next steps
- Install the official compiler from the Kaggle dataset `metric/gemma-4-developer-agent-wheelhouse`
  (adk_submission + google_adk wheels) and compile the agent locally.
- Add a Kaggle notebook under `kaggle/` that runs the agent on a subset of the public tasks.
- Read the pinned starter notebook:
  https://www.kaggle.com/code/ryanholbrook/getting-started-gemma-4-developer-agent
- Fine-tuning (LoRA) is a later phase and needs a much larger GPU than the laptop has.

## Preferences
- Give complete implementations, not snippets.
- German locale for decimals in prose (4,5 not 4.5); files keep normal syntax.

## Reference
- https://github.com/bansal1600/kaggle-finetune-gemma (source of the digest above)
