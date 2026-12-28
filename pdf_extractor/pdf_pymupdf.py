"""Structured PDF extraction powered by PyMuPDF (modern `pymupdf` API)."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pymupdf

from pdf_extractor.base import (
    ExtractedBlock,
    ExtractedDocument,
    ExtractedPage,
)
from pdf_extractor.pdf_font_repair import (
    extract_rtl_text_blocks,
    has_corrupted_arabic_encoding,
    is_predominantly_rtl,
    repair_pdf_tounicode_in_memory,
)
from pdf_extractor.tables import rows_to_markdown_table


def _rect_overlap_ratio(
    block_bbox: tuple[float, float, float, float],
    table_bbox: tuple[float, float, float, float],
) -> float:
    """Compute fraction of block area covered by table bbox to avoid duplicate table text."""
    bx0, by0, bx1, by1 = block_bbox
    tx0, ty0, tx1, ty1 = table_bbox

    ix0 = max(bx0, tx0)
    iy0 = max(by0, ty0)
    ix1 = min(bx1, tx1)
    iy1 = min(by1, ty1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0

    block_area = max((bx1 - bx0) * (by1 - by0), 1e-6)
    inter_area = (ix1 - ix0) * (iy1 - iy0)
    return inter_area / block_area


def _estimate_body_font_size(raw_pages: list[dict[str, Any]]) -> float:
    """Estimate dominant body font size across the document weighted by character count."""
    size_counts: Counter[float] = Counter()
    for page_dict in raw_pages:
        for block in page_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = span.get("text", "").strip()
                    if text:
                        rounded = round(float(span.get("size", 11.0)), 1)
                        size_counts[rounded] += len(text)
    if not size_counts:
        return 11.0
    return size_counts.most_common(1)[0][0]


def _classify_heading_level(
    max_size: float,
    body_size: float,
    text: str,
    *,
    is_bold: bool = False,
) -> int | None:
    """Infer heading level from relative font size (or short bold standalone lines)."""
    if not text or len(text) > 220 or text.count("\n") > 2:
        return None
    ratio = max_size / max(body_size, 1.0)
    if ratio >= 1.6:
        return 1
    if ratio >= 1.35:
        return 2
    if ratio >= 1.18:
        return 3
    if (
        is_bold
        and "\n" not in text
        and 3 <= len(text) <= 100
        and not text.endswith((".", "؛", "،", ":"))
    ):
        return 3
    return None


class PyMuPDFExtractor:
    """Extracts pages, headings, tables (Markdown), and scanned-page signals from PDF bytes."""

    def __init__(
        self,
        *,
        min_text_chars_per_page: int = 25,
        extract_tables: bool = True,
    ) -> None:
        self.min_text_chars_per_page = min_text_chars_per_page
        self.extract_tables = extract_tables

    def extract_bytes(self, data: bytes, *, filename: str = "") -> ExtractedDocument:
        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            # Repair broken Word B-series Persian ToUnicode CMaps purely in memory (zero OCR).
            doc, repaired_fonts_count = repair_pdf_tounicode_in_memory(doc)
            page_count = doc.page_count
            raw_dicts: list[dict[str, Any]] = [doc[i].get_text("dict") for i in range(page_count)]
            body_font_size = _estimate_body_font_size(raw_dicts)

            pages: list[ExtractedPage] = []
            scanned_pages = 0
            image_pages = 0
            rtl_geometric_pages = 0
            garbled_encoding_pages = 0

            for page_idx in range(page_count):
                page = doc[page_idx]
                page_number = page_idx + 1
                page_dict = raw_dicts[page_idx]

                table_entries: list[tuple[float, tuple[float, float, float, float], str]] = []
                if self.extract_tables:
                    try:
                        table_finder = page.find_tables()
                        for table in table_finder.tables:
                            md = rows_to_markdown_table(table.extract())
                            if md:
                                bbox = tuple(float(v) for v in table.bbox)
                                table_entries.append((bbox[1], bbox, md))
                    except Exception:
                        # Table detection is best-effort; never fail text extraction on tricky PDFs
                        table_entries = []

                positioned_blocks: list[tuple[float, float, ExtractedBlock]] = []

                for t_y0, _t_bbox, md_table in table_entries:
                    positioned_blocks.append(
                        (
                            t_y0,
                            0.0,
                            ExtractedBlock(
                                block_type="table",
                                raw_text=md_table,
                                page_number=page_number,
                            ),
                        )
                    )

                table_bboxes = [entry[1] for entry in table_entries]
                page_plain_sample = page.get_text("text")
                use_rtl_geometry = (
                    repaired_fonts_count > 0 or is_predominantly_rtl(page_plain_sample)
                )

                if use_rtl_geometry:
                    rtl_geometric_pages += 1
                    rtl_blocks = extract_rtl_text_blocks(page, table_bboxes=table_bboxes)
                    for y0, x0, raw_text, max_font_size, is_bold in rtl_blocks:
                        heading_level = _classify_heading_level(
                            max_font_size,
                            body_font_size,
                            raw_text,
                            is_bold=is_bold,
                        )
                        block_type = "heading" if heading_level is not None else "paragraph"
                        positioned_blocks.append(
                            (
                                y0,
                                x0,
                                ExtractedBlock(
                                    block_type=block_type,
                                    raw_text=raw_text,
                                    page_number=page_number,
                                    heading_level=heading_level,
                                    meta={
                                        "max_font_size": round(max_font_size, 1),
                                        "is_bold": is_bold,
                                        "rtl_reconstructed": True,
                                    },
                                ),
                            )
                        )
                else:
                    for block in page_dict.get("blocks", []):
                        if block.get("type") != 0:
                            continue
                        bbox = tuple(float(v) for v in block.get("bbox", (0, 0, 0, 0)))
                        if any(_rect_overlap_ratio(bbox, tb) >= 0.5 for tb in table_bboxes):
                            continue

                        line_texts: list[str] = []
                        max_font_size = 0.0
                        is_bold = False
                        for line in block.get("lines", []):
                            spans_text: list[str] = []
                            for span in line.get("spans", []):
                                txt = span.get("text", "")
                                if txt.strip():
                                    max_font_size = max(max_font_size, float(span.get("size", 0.0)))
                                    if int(span.get("flags", 0)) & 16:
                                        is_bold = True
                                spans_text.append(txt)
                            joined_line = "".join(spans_text).strip()
                            if joined_line:
                                line_texts.append(joined_line)

                        raw_text = "\n".join(line_texts).strip()
                        if not raw_text:
                            continue

                        heading_level = _classify_heading_level(
                            max_font_size,
                            body_font_size,
                            raw_text,
                            is_bold=False,
                        )
                        block_type = "heading" if heading_level is not None else "paragraph"
                        positioned_blocks.append(
                            (
                                bbox[1],
                                bbox[0],
                                ExtractedBlock(
                                    block_type=block_type,
                                    raw_text=raw_text,
                                    page_number=page_number,
                                    heading_level=heading_level,
                                    meta={
                                        "max_font_size": round(max_font_size, 1),
                                        "is_bold": is_bold,
                                    },
                                ),
                            )
                        )

                positioned_blocks.sort(key=lambda item: (item[0], item[1]))
                blocks = [item[2] for item in positioned_blocks]

                page_text_joined = "\n".join(b.raw_text for b in blocks)
                char_count = sum(len("".join(b.raw_text.split())) for b in blocks)
                image_count = len(page.get_images())
                if image_count > 0:
                    image_pages += 1

                encoding_corrupted = has_corrupted_arabic_encoding(page_text_joined)
                if encoding_corrupted:
                    garbled_encoding_pages += 1

                is_likely_scanned = (
                    (char_count < self.min_text_chars_per_page and image_count > 0)
                    or encoding_corrupted
                )
                if is_likely_scanned:
                    scanned_pages += 1

                pages.append(
                    ExtractedPage(
                        page_number=page_number,
                        blocks=blocks,
                        has_tables=bool(table_entries),
                        is_likely_scanned=is_likely_scanned,
                        layout_meta={
                            "char_count": char_count,
                            "image_count": image_count,
                            "encoding_corrupted": encoding_corrupted,
                            "width": round(float(page.rect.width), 1),
                            "height": round(float(page.rect.height), 1),
                        },
                    )
                )

            # Only classify the entire document as scanned when a majority of its pages
            # lack usable text or have corrupted encoding — never because a few cover or
            # decorative pages contain images inside an otherwise clean digital book.
            majority_threshold = max(1, (page_count + 1) // 2)
            doc_is_scanned = scanned_pages > 0 and (
                scanned_pages >= majority_threshold
                or garbled_encoding_pages >= majority_threshold
            )
            return ExtractedDocument(
                doc_type="pdf",
                page_count=page_count,
                pages=pages,
                is_scanned=doc_is_scanned,
                metadata={
                    "filename": filename,
                    "body_font_size": body_font_size,
                    "scanned_pages": scanned_pages,
                    "repaired_fonts_count": repaired_fonts_count,
                    "rtl_geometric_pages": rtl_geometric_pages,
                    "garbled_encoding_pages": garbled_encoding_pages,
                    "pdf_title": (doc.metadata or {}).get("title") or "",
                    "pdf_author": (doc.metadata or {}).get("author") or "",
                },
            )
        finally:
            doc.close()
