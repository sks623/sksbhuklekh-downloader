import csv
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from src.config.settings import DEFAULT_OUTPUT_MODE, OUTPUT_DIR


CSV_HEADER = [
    "Tahasil",
    "Tenant",
    "Water Tax",
    "Rent",
    "Cess",
    "Other Cess",
    "Description",
    "Special Case",
    "Publication Date",
    "Tax Date",
    "Khatiyan",
    "Village",
    "Plot Number",
    "Kisam",
    "Kisam Details",
    "Area",
    "Remarks",
]


def safe_filename(value: str) -> str:
    value = re.sub(r'[<>:"/\\\\|?*]+', "_", value or "unknown")
    value = re.sub(r"\s+", " ", value).strip()
    return value[:120] or "unknown"


class CsvExporter:
    def __init__(self, output_dir: Path = OUTPUT_DIR, mode: str = DEFAULT_OUTPUT_MODE):
        self.mode = mode
        self.base_dir = output_dir / datetime.now().strftime("%d%m%Y")
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.headers_written: set[Path] = set()

    def file_for(self, tahasil_name: str, village_name: str) -> Path:
        if self.mode == "per_village":
            folder = self.base_dir / safe_filename(tahasil_name)
            folder.mkdir(parents=True, exist_ok=True)
            return folder / f"{safe_filename(village_name)}.csv"
        return self.base_dir / f"DATAEXPORT_{safe_filename(tahasil_name)}.csv"

    def append(self, tahasil_name: str, village_name: str, khatiyan_data: dict) -> int:
        path = self.file_for(tahasil_name, village_name)
        first_write = path not in self.headers_written and (not path.exists() or path.stat().st_size == 0)
        plots = khatiyan_data.get("plots") or [["", "", "", "", ""]]
        with path.open("a", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            if first_write:
                writer.writerow(CSV_HEADER)
            for plot in plots:
                normalized = (plot + ["", "", "", "", ""])[:5]
                writer.writerow([
                    tahasil_name,
                    khatiyan_data.get("tenant", ""),
                    khatiyan_data.get("water_tax", ""),
                    khatiyan_data.get("rent", ""),
                    khatiyan_data.get("cess", ""),
                    khatiyan_data.get("other_cess", ""),
                    khatiyan_data.get("description", ""),
                    khatiyan_data.get("special_case", ""),
                    khatiyan_data.get("publication_date", ""),
                    khatiyan_data.get("tax_date", ""),
                    khatiyan_data.get("khatiyan_text", ""),
                    village_name,
                    *normalized,
                ])
        self.headers_written.add(path)
        return len(plots)

    def stats(self) -> dict:
        csv_files = list(self.base_dir.rglob("*.csv")) if self.base_dir.exists() else []
        size = sum(os.path.getsize(path) for path in csv_files)
        return {"files": len(csv_files), "size_mb": round(size / (1024 * 1024), 2)}


def export_run_csv(db, village_ids, mode='per_tahasil', output_dir=OUTPUT_DIR):
    """Rebuild from durable records once; atomic replacement never appends duplicates."""
    from src.excel_exporter import _excel_row, is_total_row
    exporter = CsvExporter(output_dir=output_dir, mode=mode)
    groups = {}
    export_ids = village_ids
    if mode == 'per_tahasil' and village_ids:
        # A later partial run must preserve other villages in the same dated file.
        with db.connect() as conn:
            marks = ','.join('?' for _ in village_ids)
            export_ids = [r[0] for r in conn.execute(f'SELECT id FROM villages WHERE tahasil_id IN (SELECT tahasil_id FROM villages WHERE id IN ({marks}))', village_ids)]
    for row in db.final_export_rows(export_ids):
        if not is_total_row(row):
            path = exporter.file_for(row['tahasil'], row['village'])
            groups.setdefault(path, []).append(_excel_row(row))
    paths = []
    for path, rows in groups.items():
        fd, temporary = tempfile.mkstemp(prefix=path.stem+'_', suffix='.tmp', dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8-sig', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(CSV_HEADER)
                writer.writerows(rows)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            paths.append(str(path))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return {'files': paths}

