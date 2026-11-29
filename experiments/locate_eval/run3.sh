#!/bin/bash
# Three locate.py ranking variants, each on its own copy of the repositories (run in WSL).
cd ~/leval
LOC_STEM=1 python3 eval_locate.py locate_v.py --repos ~/repos_b --out stem.json > stem.log 2>&1 &
LOC_CODE=0.3 python3 eval_locate.py locate_v.py --repos ~/repos_c --out code.json > code.log 2>&1 &
LOC_STEM=1 LOC_CODE=0.3 python3 eval_locate.py locate_v.py --repos ~/repos_d --out both.json > both.log 2>&1 &
wait
echo done > done.flag
