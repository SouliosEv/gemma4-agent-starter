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
    scripts/build_submission.py validates the rules, builds dist/submission.zip
    docs/experiments.md         log of every submission

## Build and submit

    python scripts/build_submission.py
    kaggle competitions submit -c gemma-4-developer-agent -f dist/submission.zip -m "v1 baseline"

One submission per day; scoring takes roughly 6-10 hours.
