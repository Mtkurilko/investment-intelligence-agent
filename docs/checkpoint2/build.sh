#!/bin/sh
# builds the checkpoint 2 write-up (PDF + Word) and the test-case spreadsheet
#   sh docs/checkpoint2/build.sh
set -e
cd "$(dirname "$0")/../.."

FIRST="eval/results/checkpoint2/20261130-103703/results.json eval/results/checkpoint2/20261130-131035/results.json"
RERUNS="eval/results/checkpoint2/20261130-133455/results.json eval/results/checkpoint2/20261130-134237/results.json"

dot -Tpng -Gdpi=300 docs/architecture.dot -o docs/architecture.png
.venv/bin/python docs/checkpoint2/fill_tables.py $FIRST $RERUNS
uv run --quiet --with openpyxl python docs/checkpoint2/export_test_cases.py $FIRST $RERUNS

pandoc docs/checkpoint2/checkpoint2_filled.md -o docs/checkpoint2/Kurilko_Checkpoint2.pdf \
  --pdf-engine=xelatex --no-highlight -H docs/checkpoint2/style.tex \
  -V geometry:margin=1in -V fontsize=12pt -V mainfont="Times New Roman" -V monofont="Menlo" -V monofontoptions="Scale=0.85"

pandoc docs/checkpoint2/checkpoint2_filled.md -o docs/checkpoint2/Kurilko_Checkpoint2.docx \
  --no-highlight --reference-doc=docs/checkpoint2/reference.docx

cp eval/results/checkpoint2/20261130-134237/traces/20261130-134237-114b3e.jsonl docs/checkpoint2/execution_trace.jsonl
echo "built docs/checkpoint2/Kurilko_Checkpoint2.pdf, .docx and Kurilko_Test_Cases.xlsx"
