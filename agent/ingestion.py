import pandas as pd
import pdfplumber
from pathlib import Path


class FileIngester:
    """Parse CSV, Excel, or PDF files into a normalised list of dicts."""

    def ingest(self, filepath: str) -> tuple[list[dict], dict]:
        path   = Path(filepath)
        suffix = path.suffix.lower()

        if suffix == ".csv":
            return self._csv(path)
        elif suffix in (".xlsx", ".xls"):
            return self._excel(path)
        elif suffix == ".pdf":
            return self._pdf(path)
        else:
            raise ValueError(f"Unsupported format: {suffix}")

    # ── Format handlers ───────────────────────────────────────────────────

    def _csv(self, path: Path) -> tuple[list[dict], dict]:
        df   = pd.read_csv(path, dtype=str).fillna("")
        meta = {"format": "csv", "rows": len(df), "columns": list(df.columns)}
        return df.to_dict(orient="records"), meta

    def _excel(self, path: Path) -> tuple[list[dict], dict]:
        xl = pd.ExcelFile(path)
        best_df, best_sheet = None, None
        for sheet in xl.sheet_names:
            df = xl.parse(sheet, dtype=str).fillna("")
            if best_df is None or len(df) > len(best_df):
                best_df, best_sheet = df, sheet
        meta = {
            "format":  "excel",
            "sheet":   best_sheet,
            "rows":    len(best_df),
            "columns": list(best_df.columns),
        }
        return best_df.to_dict(orient="records"), meta

    def _pdf(self, path: Path) -> tuple[list[dict], dict]:
        rows = []
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                for table in (page.extract_tables() or []):
                    if not table:
                        continue
                    headers = [str(h).strip() for h in table[0]]
                    for row in table[1:]:
                        rows.append(
                            {h: str(c or "").strip()
                             for h, c in zip(headers, row)}
                        )
        meta = {
            "format":  "pdf",
            "rows":    len(rows),
            "columns": list(rows[0].keys()) if rows else [],
        }
        return rows, meta
