"""Turn each RFQ file into plain text. Only this file knows about formats."""
from pathlib import Path

import openpyxl
import pdfplumber


class NeedsReview(Exception):
    """The whole RFQ must go to a person."""

    def __init__(self, reason, flag):
        super().__init__(reason)
        self.flag = flag


def read_text(path):
    return Path(path).read_text(encoding="utf-8", errors="replace")


def read_pdf(path):
    with pdfplumber.open(path) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    if not text.strip():
        raise NeedsReview("PDF has no text layer: needs OCR or a vision model", "unreadable_file")
    return text


def read_excel(path):
    rows = []
    for sheet in openpyxl.load_workbook(path, data_only=True).worksheets:
        rows.append(f"[sheet: {sheet.title}]")
        for row in sheet.iter_rows(values_only=True):
            cells = ["" if c is None else str(c).strip() for c in row]
            if any(cells):
                rows.append(" | ".join(cells))
    return "\n".join(rows)


def read_photo(path):
    # STUB. Production: a vision model reads the photo into the same schema.
    raise NeedsReview("photo source: needs OCR or a vision model", "stub")


READERS = {".txt": read_text, ".eml": read_text, ".pdf": read_pdf, ".xlsx": read_excel,
           ".png": read_photo, ".jpg": read_photo, ".jpeg": read_photo}


def read_rfq(path):
    reader = READERS.get(Path(path).suffix.lower())
    if reader is None:
        raise NeedsReview(f"unsupported file type {Path(path).suffix}", "unsupported_format")
    return reader(path)
