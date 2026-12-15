import re
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from src.config.settings import OUTPUT_DIR
from src.csv_exporter import CSV_HEADER
from src.db import Database


TOTAL_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\btotal\b",
        r"\bgrand\s+total\b",
        r"ମୋଟ",
        r"ସର୍ବମୋଟ",
    )
]


def generate_final_excel(db: Database, village_ids: list[int] | None = None, output_dir: Path = OUTPUT_DIR) -> dict[str, Any]:
    base_dir = output_dir / datetime.now().strftime("%d%m%Y")
    base_dir.mkdir(parents=True, exist_ok=True)
    path = base_dir / "FINAL_SORTED_ROR.xlsx"

    rows = [row for row in db.final_export_rows(village_ids) if not is_total_row(row)]
    summary_village_ids = village_ids or [int(row["id"]) for row in db.villages(limit=100000)]
    summary = db.selection_status(summary_village_ids)["villages"]
    failed_missing = db.failed_or_missing_rows(summary_village_ids)

    workbook = Workbook()
    ror_sheet = workbook.active
    ror_sheet.title = "ROR Data"
    _write_sheet(ror_sheet, CSV_HEADER, [_excel_row(row) for row in rows])

    summary_sheet = workbook.create_sheet("Village Summary")
    _write_sheet(summary_sheet, [
        "Tahasil",
        "Village",
        "Alias",
        "Status",
        "Total Khatas",
        "Scraped",
        "Failed",
        "Pending",
        "Completion %",
        "Last Updated",
    ], [
        [
            row.get("tahasil_name", ""),
            row.get("name", ""),
            row.get("name_alias", ""),
            row.get("status", ""),
            row.get("total_khatiyans", 0),
            row.get("scraped_khatiyans", 0),
            row.get("failed_khatiyans", 0),
            row.get("pending_khatiyans", 0),
            row.get("completion_percent", 0),
            row.get("last_updated", ""),
        ]
        for row in summary
    ])

    missing_sheet = workbook.create_sheet("Failed or Missing Khatas")
    _write_sheet(missing_sheet, [
        "Tahasil",
        "Village",
        "Khata Number",
        "Status",
        "Retry Count",
        "Updated At",
    ], [
        [
            row.get("tahasil", ""),
            row.get("village", ""),
            row.get("khatiyan_text") or row.get("khatiyan_number", ""),
            row.get("status", ""),
            row.get("retry_count", 0),
            row.get("updated_at", ""),
        ]
        for row in failed_missing
    ])

    workbook.save(path)
    return {
        "path": str(path),
        "rows": len(rows),
        "villages": len(summary),
        "failed_or_missing": len(failed_missing),
    }


def is_total_row(row: dict[str, Any]) -> bool:
    # A genuine numeric plot can mention totals in its descriptive remarks.
    if re.search(r'[0-9୦-୯]', str(row.get('plot_number') or '')):
        return False
    text = " ".join(
        str(row.get(key) or "")
        for key in ("plot_number", "kisam", "kisam_details", "area", "remarks")
    )
    return any(pattern.search(text) for pattern in TOTAL_PATTERNS)


def _excel_row(row: dict[str, Any]) -> list[Any]:
    return [
        row.get("tahasil", ""),
        row.get("tenant", ""),
        row.get("water_tax", ""),
        row.get("rent", ""),
        row.get("cess", ""),
        row.get("other_cess", ""),
        row.get("description", ""),
        row.get("special_case", ""),
        row.get("publication_date", ""),
        row.get("tax_date", ""),
        row.get("khatiyan_text") or row.get("khatiyan_number", ""),
        row.get("village", ""),
        row.get("plot_number", ""),
        row.get("kisam", ""),
        row.get("kisam_details", ""),
        row.get("area", ""),
        row.get("remarks", ""),
    ]


def _write_sheet(sheet, headers: list[str], rows: list[list[Any]]) -> None:
    sheet.append(headers)
    header_fill = PatternFill("solid", fgColor="E8F0F2")
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "A2"
    for column in range(1, len(headers) + 1):
        letter = get_column_letter(column)
        max_length = max(
            len(str(sheet.cell(row=row_index, column=column).value or ""))
            for row_index in range(1, min(sheet.max_row, 200) + 1)
        )
        sheet.column_dimensions[letter].width = min(max(max_length + 2, 12), 42)
