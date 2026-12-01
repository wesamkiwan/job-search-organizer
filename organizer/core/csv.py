"""CSV downloads shared by the app (dashboard tables, application list)."""

import csv
from collections.abc import Iterable, Sequence

from django.http import HttpResponse


def safe_cell(value: str) -> str:
    """Protect against "CSV injection": a cell starting with =, +, -, @ is run as a
    formula by Excel or LibreOffice when the file is opened. A leading apostrophe makes
    it plain text. (A job title from a website could start with "=HYPERLINK(...)".)"""
    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def csv_response(
    filename: str, headers: Sequence[str], rows: Iterable[Sequence[str]]
) -> HttpResponse:
    """A CSV file download that opens correctly in Excel, also a German one."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    # The "byte order mark" tells Excel that the file is UTF-8 (umlauts, the en dash).
    response.write("﻿")
    # Semicolons: what Excel expects in German (and many European) settings; with commas
    # a German Excel puts every line into a single column.
    writer = csv.writer(response, delimiter=";")
    writer.writerow([safe_cell(header) for header in headers])
    for row in rows:
        writer.writerow([safe_cell(cell) for cell in row])
    return response
