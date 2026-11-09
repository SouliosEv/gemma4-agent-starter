# Local lab in WSL (laptop GPU, no Kaggle quota)

The eval and lab notebooks, run on the laptop's RTX 5070 Ti (12 GB) in WSL2 Ubuntu-24.04 with the
small models (E4B, E2B). The cells are the Kaggle notebooks' cells. `--local` changes only three
things: no wheelhouse install (the venv already has everything), results go to `runs/<name>/`
in the repo, and vLLM gets a smaller memory share and two memory-only flags
(`--max-num-seqs 4`, no image/audio inputs). `scripts/local_lab_setup.py` recreates Kaggle's
`/kaggle/input` layout, so the scorer-like sandbox and the harness find their files where they
expect them.

**What it is good for:** how the tool scripts and the sandbox behave when an agent uses them; the
vLLM gemma4 parser freeze (the parser is the same code for every model size); and everything
about the Small Model Prize agent, which runs on the same model. **What it is not:** evidence that
a change helps the 31B agent. E4B makes different mistakes, and laptop timing is not the
scorer's.

## One-time setup (WSL terminal)

```bash
# 1. Kaggle token (never print it)
mkdir -p ~/.kaggle && cp /mnt/c/Users/souli/.kaggle/access_token ~/.kaggle/ && chmod 600 ~/.kaggle/access_token

# 2. Kaggle's directory layout, owned by you
sudo mkdir -p /kaggle && sudo chown "$USER:" /kaggle

# 3. Harness packages into the lab venv (Kaggle wheelhouse versions; vllm/torch untouched),
#    plus a Jupyter kernel named gemma-lab
cd /mnt/c/Development/gemma4-agent-starter
~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py --install

# 4. Competition files without snapshots/graphs/embeddings (30 MB), the two scorer-sandbox
#    datasets (190 MB), the model link /kaggle/input/models/.../gemma-4-e4b-it-qat-w4a16-ct/2
~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py --model e4b --model-dir ~/models/e4b
```

The script prints a status block at the end (snapshots, datasets, model link, imports). Re-running
it is cheap: anything already present is skipped.

## Does E4B fit? (first test, before any notebook)

```bash
~/gemma-lab/.venv/bin/vllm serve /kaggle/input/models/google/gemma-4/other/gemma-4-e4b-it-qat-w4a16-ct/2 \
  --max-model-len 32768 --dtype bfloat16 --gpu-memory-utilization 0.90 \
  --max-num-seqs 4 --limit-mm-per-prompt '{"image": 0, "audio": 0}' \
  --enable-auto-tool-choice --tool-call-parser gemma4 --reasoning-parser gemma4 --port 8000
```

Watch for `Maximum concurrency for 32768 tokens per request` in the log: at least 1.0 means a
full-length task fits. In a second terminal:
`curl -s localhost:8000/v1/completions -H 'Content-Type: application/json' -d '{"model":"/kaggle/input/models/google/gemma-4/other/gemma-4-e4b-it-qat-w4a16-ct/2","prompt":"def add(a, b):","max_tokens":40}'`.
**Stop this server (Ctrl+C) before running a notebook**: the notebook starts its own on port 8000.
Measured 2026-11-09: weights 9,21 GiB, KV cache for 32768 tokens 0,6 GiB; 0.85 fell short by a
hair, 0.90 is the default. If vLLM reports too little FREE memory at start (Windows holds part of
the card for the display), use 0.88. Do not add `"video": 0`: with every modality at 0, vLLM
0.19.1 runs Gemma 4 in text-only mode, which failed here (negative KV cache memory on an empty GPU).
After changing these flags, `rm -rf ~/.cache/vllm/torch_compile_cache`: a compiled graph from the
other mode is reused and crashes with `'NoneType' object has no attribute 'size'`. The notebook builders take the same values through
`--gpu-util 0.88` and `--vllm-arg=--enforce-eager`.

## Lab: one task at a time

```bash
# Windows (repo root): build the notebook; it lands in local/ (git-ignored)
python scripts/build_lab_notebook.py --local --model e4b --run-name lab_e4b

# WSL: the snapshot of every task you want to run
~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py --no-data --tasks fastapi_15588 fastapi_14616
```

Open the repo in a WSL window (`code /mnt/c/Development/gemma4-agent-starter` from the WSL
terminal, or VS Code "WSL: Open Folder in WSL"), open `local/lab_e4b.ipynb`, select the kernel
**gemma-lab**, Run All, then work in the last cell exactly as in the Kaggle lab:
`run_one('fastapi_15588', 'E4B: replace.py')`, `show_trace()`, `show_patch()`, `history()`.

## Smoke run: a fixed subset, headless

```bash
# Windows
python scripts/build_notebook.py --local --model e4b --subset kaggle/eval_subset.json --run-name e4b_k22_smoke20

# WSL: snapshots (3,2 GB for these 20), then run it in tmux so closing VS Code does not stop it
~/gemma-lab/.venv/bin/python scripts/local_lab_setup.py --no-data --subset kaggle/eval_subset.json
tmux new -s smoke
cd /mnt/c/Development/gemma4-agent-starter
~/gemma-lab/.venv/bin/jupyter nbconvert --to notebook --execute --ExecutePreprocessor.timeout=-1 \
  --ExecutePreprocessor.kernel_name=gemma-lab local/e4b_k22_smoke20.ipynb --output e4b_k22_smoke20.done.ipynb
```

Results appear task by task in `runs/e4b_k22_smoke20/results/` (`task_results.jsonl`, patches,
tool logs), readable from Windows with `scripts/show_task.py`. Keep the laptop on power and
stop Windows from sleeping during the run; sleep kills it.

## Known differences from Kaggle

- 1 GPU and tensor parallel 1; the scorer's hardware for small models is not published.
- The watchdog's `free_gpus()` waits until under 2 GB of GPU memory is in use. On a laptop the
  Windows display already holds some, so after a vLLM restart it may wait the full 240 s.
  It then carries on anyway.
- Wall clock per call differs, so the 7,5 min task clock binds at a different call count than on
  Kaggle. Compare call counts and outcomes across local runs, not timings against Kaggle.
