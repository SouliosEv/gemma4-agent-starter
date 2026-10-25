# Gemma 4 Developer Agent - starter

Entry for https://www.kaggle.com/competitions/gemma-4-developer-agent

You submit a zip with an agent config, not predictions. Kaggle runs the agent on about 120 hidden
GitHub issues; score = fraction whose hidden tests pass.

## Layout

    submission/               exactly what goes into submission.zip
      agent.yaml                root agent: model, tools, prompt, sampling
      eval_config.yaml          per-task budgets
      configs/sampling.yaml     temperature, output cap, thinking off
      prompts/system.md         system prompt - the main lever before fine-tuning
    scripts/build_submission.py validates the rules, compiles, builds dist/submission.zip
    scripts/compile_check.py    compiles submission/ with the organisers' compiler
    scripts/build_notebook.py   regenerates the Kaggle eval notebook from submission/
    kaggle/                     the eval notebook and its fixed 20-task subset
    docs/workflow.md            how to work on this: testing tiers, what runs where
    docs/competition.md         the verified spec, read from HARNESS_README.md
    docs/experiments.md         log of every submission

## Setup

Python 3.12 (swegemma requires >= 3.12, and the harness ships cp312 wheels):

    py -3.12 -m venv .venv
    .venv/Scripts/python.exe -m pip install -r requirements.txt

The compiler is not on PyPI. With a Kaggle token in ~/.kaggle/access_token and the competition
rules accepted:

    kaggle datasets download metric/gemma-4-developer-agent-wheelhouse -f google_adk-1.36.1-py3-none-any.whl -p vendor/wheels -q --unzip
    kaggle datasets download metric/gemma-4-developer-agent-wheelhouse -f adk_submission-0.2.13-py3-none-any.whl -p vendor/wheels -q --unzip
    kaggle datasets download metric/gemma-4-developer-agent-wheelhouse -f swegemma-0.2.11-py3-none-any.whl -p vendor/wheels -q --unzip
    .venv/Scripts/python.exe -m pip install vendor/wheels/google_adk-*.whl vendor/wheels/adk_submission-*.whl
    .venv/Scripts/python.exe -m pip install --no-deps vendor/wheels/swegemma-*.whl
    .venv/Scripts/python.exe -m pip install rich cachetools networkx python-dotenv docker

swegemma is installed without its dependencies on purpose: torch, torchvision and transformers
are only needed to serve the model, not to compile a submission.

## Build and submit

    python scripts/build_submission.py
    kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "v1 baseline"

One submission per day; scoring takes roughly 6-10 hours.
