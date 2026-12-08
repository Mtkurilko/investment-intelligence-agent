"""Spreadsheet of every test case with the before/after results and actual answers.
   uv run --with openpyxl python docs/final/export_test_cases.py <before results.json> <after results.json>"""
import json
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[2]
cases = json.loads((ROOT / "eval" / "test_cases.json").read_text())["cases"]
before = {r["id"]: r for r in json.loads(Path(sys.argv[1]).read_text())}
after = {r["id"]: r for r in json.loads(Path(sys.argv[2]).read_text())}

wb = Workbook()
ws = wb.active
ws.title = "Test cases"
cols = ["ID", "Category", "Title", "Input", "Test conditions", "Expected behavior", "Pass/fail rule",
        "Before", "Before trace ID", "Before failed checks", "After", "After trace ID", "After: actual output",
        "After: tool calls", "After: seconds"]
ws.append(cols)
for c in cases:
    b, a = before.get(c["id"]), after.get(c["id"])
    ws.append([c["id"], c["category"], c["title"], c["input"], c["conditions"], c["expected"], c["pass_rule"],
               "PASS" if b and b["passed"] else "FAIL", b["trace_id"] if b else "", "; ".join(b["failed_checks"]) if b else "",
               "PASS" if a and a["passed"] else "FAIL", a["trace_id"] if a else "", a["answer"][:3000] if a else "",
               ", ".join(a["tools"]) if a else "", a["seconds"] if a else ""])
widths = [6, 22, 24, 38, 32, 44, 44, 9, 24, 40, 9, 24, 70, 30, 9]
for i, w in enumerate(widths):
    ws.column_dimensions[chr(65 + i)].width = w
for cell in ws[1]:
    cell.font = Font(bold=True)
    cell.fill = PatternFill("solid", fgColor="DDDDDD")
for row in ws.iter_rows(min_row=2):
    for cell in row:
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for res in (row[7], row[10]):
        res.fill = PatternFill("solid", fgColor="D9EAD3" if res.value == "PASS" else "F4CCCC")
ws.freeze_panes = "B2"
out = ROOT / "docs" / "Kurilko_Test_Cases.xlsx"
wb.save(out)
print("wrote", out)
