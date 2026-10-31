# Verified competition facts

Source: `HARNESS_README.md` from the competition Data tab (49 KB, 2026-09-25), read on
2026-10-11, plus the organisers' `sample_submission/` and the installed `swegemma` 0.2.11 /
`adk-submission` 0.2.13 wheels. This file replaces the second-hand digest in `CLAUDE.md`
wherever the two disagree. Section numbers below refer to `HARNESS_README.md`.

A local copy lives in `data/competition/` (git-ignored): `HARNESS_README.md`, `tasks.jsonl`
and `sample/` (the organisers' reference submission).

## From the official competition pages (read 2026-10-31)

Copy in `data/competition/kaggle_pages_2026-10-31.json`. Read with
`KAGGLE_COMPETITION=gemma-4-developer-agent kaggle competitions pages list --content --format json`
(the CLI cannot take the competition name as an argument for `pages`).

- **The 12 h limit is official** (Evaluation page): "Your agent has a limit of 12 hours to submit
  patches for all tasks, inclusive of sandbox setup time, but excluding time for patch
  validation." HARNESS_README.md does not mention it; it was in our notes second-hand until now.
- **Four base models are allowed**, not one: `gemma-4-31b-it-qat-w4a16-ct`,
  `gemma-4-12b-it-qat-w4a16-ct`, `gemma-4-e4b-it-qat-w4a16-ct`, `gemma-4-e2b-it-qat-w4a16-ct`.
  Every agent and sub-agent in one submission must use the same one.
- **4x L4 sessions burn GPU quota at twice the T4/P100 rate**, and the organisers may raise it.
  L4s are only for notebooks attached to this competition, with internet off.

## Submission contract (2.2 - 2.4)

- Exactly one root config: `agent.yaml`, `agent.yml`, `root_agent.yaml` or `root_agent.yml`.
  Zero raises `MissingRootConfigError`, more than one `MultipleRootConfigsError`.
- Optional: `eval_config.yaml`, `configs/`, `prompts/`, `sub_agents/`, `adapters/`, `skills/`.
- `!include <relative path>`: `.md`/`.txt` load as raw strings, `.yaml`/`.yml` are parsed
  recursively (depth <= 10, cycles detected). Absolute paths, `..` and symlinks are blocked.
- Allowed extensions: `.yaml .yml .md .txt .py .json .safetensors`. `.bin`, `.pt`, `.pth` are
  rejected; adapter weights must be `.safetensors`.
- Hard limit: total unpacked size < 3 GiB, adapters included.
- Safety ceilings: 10.000 files, 1.000 YAML files, 50 MiB per YAML, 1.000.000 instruction chars
  per agent (10.000.000 total), 500 agents, 50 nesting levels, 1.000 skills, 500 loop iterations.
- Agent classes: `LlmAgent` (default), `SequentialAgent`, `ParallelAgent`, `LoopAgent`.
- `generate_content_config` may set temperature, top_p, top_k, max_output_tokens, penalties,
  stop_sequences, response_mime_type, seed, thinking_config. Setting `tools`,
  `system_instruction`, `http_options`, `safety_settings` or `response_schema` inside it is a
  validation error.
- `max_output_tokens`: 1 - 32.768, default 16.384. `thinking_budget`: 0 - 32.768, default 4.096.

## Model and adapters (3.1 - 3.4)

- One base model for the whole tree: `gemma-4-31b-it-qat-w4a16-ct`. Multiple models or another
  alias raises `ParticipantVisibleError`.
- Serving: vLLM on 4x L4, `tensor_parallel_size=4`, `max_model_len=32768`,
  `enable_lora=True`, `max_loras=8`, `max_lora_rank=128`. Thinking is enabled in the chat
  template by default.
- Different agents may use different adapters via `adapter: <name>` plus
  `adapters/<name>/{adapter_config.json,adapter_model.safetensors}`.
- Rank sizing for 31B, all linear projections: r=16 about 110-220 MB, r=32 about 220-450 MB,
  r=64 about 450-900 MB, r=128 about 0,9-1,8 GB per adapter.

## Budgets (7.1) - our own `eval_config.yaml` IS read

`scripts/inference.py` loads `evaluation:` from the submission via
`load_submission_eval_config()`. Defaults if we do not override them:

| Parameter | Key | Harness default |
|---|---|---|
| Wall clock per task | `max_time_minutes` | 60 min |
| Tool calls | `max_tool_calls` | 100 |
| Reasoning turns | `max_turns` | 500 |
| Single command timeout | `timeout_seconds` | 300 s |

Not overridable: `max_stdout_chars` 5.000, `read_file` 150 lines / 10.000 chars.
Container setup, wheel installation and snapshot extraction are **excluded** from the agent's
time budget (the clock starts at `start_agent_session()`), but they still consume the 12 h
wall clock for the whole run.

## Context handling (7.2) - corrects the digest

Context does **not** simply overflow into a zero. ADK events compaction is configured:
`compaction_interval=5`, `overlap_size=2`, `token_threshold=14.336`, `event_retention_size=5`,
plus context caching and 5 automatic retries on transient model errors.

## Patch extraction and scoring (8.1 - 8.2)

- `submit_patch()` runs `git add -N . && git diff --binary _swegemma_baseline` in `/workspace`.
- **An agent that never calls `submit_patch` still gets scored**: the harness extracts the diff
  automatically on timeout, budget exhaustion or a finished run.
- Any scratch file left in `/workspace` lands in the patch. Put reproductions in `/tmp`.
- Test files and runner configs (`test_*.py`, `*_test.py`, anything under `tests/`,
  `conftest.py`, `pytest.ini`, `pyproject.toml`, `tox.ini`, `setup.cfg`, ...) are force-reset to
  the baseline before the hidden tests run. Editing them is wasted budget.
- Patch application tries 4 fallbacks (`git apply` -p1/-3/whitespace/recount, symlink-normalised,
  -p0, GNU `patch`). A patch that applies nowhere fails the task outright.
- `resolved = True` only if pytest exits 0 **and** the JUnit XML shows passed > 0, no failures,
  no errors, and every required test node actually passed (not skipped).
- Metric: resolution rate = resolved tasks / tasks in the split.

## Public training data

`tasks.jsonl`: 129 tasks, SWE-bench schema (`instance_id`, `repo`, `base_commit`,
`problem_statement`, `hints_text`, `patch`, `test_patch`, `created_at`).
Repos: fastapi 67, rich 48, requests 13, httpx 1.
Snapshots are one `.tgz` per task, 1,5 MB (httpx) to 335 MB (fastapi), about 25 GB in total -
too much for the laptop, so they stay on Kaggle.

## The organisers' sample submission

```yaml
# sample_submission/configs/sampling.yaml
temperature: 0.2
top_p: 0.95
max_output_tokens: 16384
thinking_config:
  thinking_budget: 4096
  include_thoughts: true
```

Thinking is **on** in the official sample, with a 16.384 output cap - the opposite of our v1
(thinking off, 4.096 cap). Gotcha 1 in section 10 explains why the cap matters: a long thought
block plus a large `edit_file` payload can hit `max_output_tokens` and truncate the `<|tool_call>`
tag, which loses the whole call. The sample also wires a read-only `code_analyzer` sub-agent as an
`agent_tool` with `skip_summarization: true` to keep file exploration out of the root agent's
context (gotcha 4).

## Open questions

- Is thinking on (sample default) better than off for the resolution rate? Needs an A/B on the
  public tasks.
- What is the real wall clock per task including container setup? Decides how far
  `max_time_minutes` can be pushed without missing the 12 h limit.
