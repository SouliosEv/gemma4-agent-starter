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
    scripts/fetch_wheels.py     downloads the current ADK/swegemma wheels from Kaggle
    kaggle/                     the eval notebook and its fixed 20-task subset
    kaggle/lab/                 interactive notebook for cheap iteration (push when needed)
    docs/workflow.md            how to work on this: testing tiers, what runs where
    docs/competition.md         the verified spec, read from HARNESS_README.md
    docs/experiments.md         log of every submission

## Setup

Python 3.12 (swegemma requires >= 3.12, and the harness ships cp312 wheels):

    py -3.12 -m venv .venv
    .venv/Scripts/python.exe -m pip install -r requirements.txt

The compiler is not on PyPI: it ships in the Kaggle dataset
`metric/gemma-4-developer-agent-wheelhouse`, which the organisers republish with new versions.
With a Kaggle token in ~/.kaggle/access_token and the competition rules accepted:

    python scripts/fetch_wheels.py --install

That resolves whatever versions are currently published (google_adk, adk_submission,
adk_eval_core, swegemma), downloads them into vendor/wheels/ and installs them. swegemma goes in
without its dependencies on purpose: torch, torchvision and transformers are only needed to serve
the model, not to compile a submission.

Check it worked:

    python scripts/compile_check.py

## Build and submit

    python scripts/build_submission.py
    kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "v1 baseline"

One submission per day; scoring takes roughly 6-10 hours.
