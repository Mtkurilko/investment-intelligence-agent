#!/bin/sh
# builds the progress check (PDF + Word) from progress_check.md
#   sh docs/checkin/build.sh
set -e
cd "$(dirname "$0")/../.."

dot -Tpng -Gdpi=300 docs/architecture.dot -o docs/architecture.png

pandoc docs/checkin/progress_check.md -o docs/checkin/Kurilko_Progress_Check.pdf \
  --pdf-engine=xelatex --no-highlight -H docs/checkin/style.tex \
  -V geometry:margin=1in -V fontsize=12pt -V mainfont="Times New Roman" -V monofont="Menlo" -V monofontoptions="Scale=0.85"

pandoc docs/checkin/progress_check.md -o docs/checkin/Kurilko_Progress_Check.docx \
  --no-highlight --reference-doc=docs/checkin/reference.docx

echo "built docs/checkin/Kurilko_Progress_Check.pdf and .docx"
