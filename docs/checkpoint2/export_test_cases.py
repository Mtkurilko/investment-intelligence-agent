"""Turns eval/test_cases.json into a spreadsheet for the write-up.
   uv run --with openpyxl python docs/checkpoint2/export_test_cases.py [results.json]"""
import json
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[2]
cases = json.loads((ROOT / "eval" / "test_cases.json").read_text())["cases"]
# first two args = first full run (split in two parts), the rest = re-runs after fixes
results, reruns = {}, {}
for f in sys.argv[1:3]:
    for r in json.loads(Path(f).read_text()):
        results[r["id"]] = r
for f in sys.argv[3:]:
    for r in json.loads(Path(f).read_text()):
        reruns[r["id"]] = r  # keep the last re-run

wb = Workbook()
ws = wb.active
ws.title = "Test cases"
cols = ["ID", "Category", "Title", "Input", "Test conditions", "Expected behavior", "Pass/fail rule",
        "Result (first run)", "Trace ID", "Failed checks", "Re-run after fix", "Re-run trace ID"]
ws.append(cols)
for c in cases:
    r = results.get(c["id"])
    rr = reruns.get(c["id"])
    ws.append([c["id"], c["category"], c["title"], c["input"], c["conditions"], c["expected"], c["pass_rule"],
               ("PASS" if r["passed"] else "FAIL") if r else "not run yet",
               r["trace_id"] if r else "", "; ".join(r["failed_checks"]) if r else "",
               ("PASS" if rr["passed"] else "FAIL") if rr else "", rr["trace_id"] if rr else ""])

widths = [6, 24, 26, 40, 34, 50, 46, 12, 26, 40, 12, 26]
for i, w in enumerate(widths):
    ws.column_dimensions[chr(65 + i)].width = w
head = PatternFill("solid", fgColor="DDDDDD")
for cell in ws[1]:
    cell.font = Font(bold=True)
    cell.fill = head
for row in ws.iter_rows(min_row=2):
    for cell in row:
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for res in (row[7], row[10]):
        if res.value == "PASS":
            res.fill = PatternFill("solid", fgColor="D9EAD3")
        elif res.value == "FAIL":
            res.fill = PatternFill("solid", fgColor="F4CCCC")
ws.freeze_panes = "A2"
out = ROOT / "docs" / "checkpoint2" / "Kurilko_Test_Cases.xlsx"
wb.save(out)
print("wrote", out)
