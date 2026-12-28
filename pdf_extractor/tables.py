"""Helpers for converting extracted tables into clean Markdown representations."""

from __future__ import annotations

from collections.abc import Sequence


def _clean_cell(value: str | None) -> str:
    if value is None:
        return ""
    cleaned = str(value).replace("\r\n", "\n").replace("\r", "\n")
    cleaned = " ".join(part.strip() for part in cleaned.split("\n") if part.strip())
    return cleaned.replace("|", r"\|")


def rows_to_markdown_table(rows: Sequence[Sequence[str | None]]) -> str:
    """Convert raw row/column cells into a self-contained Markdown table."""
    cleaned_rows = [[_clean_cell(cell) for cell in row] for row in rows]
    non_empty_rows = [row for row in cleaned_rows if any(cell for cell in row)]
    if not non_empty_rows:
        return ""

    col_count = max(len(row) for row in non_empty_rows)
    padded_rows = [row + [""] * (col_count - len(row)) for row in non_empty_rows]

    header = padded_rows[0]
    separator = ["---"] * col_count
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(separator) + " |",
    ]
    for row in padded_rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)
