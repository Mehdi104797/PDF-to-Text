"""Data models for structured PDF extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

BlockType = Literal["heading", "paragraph", "table", "list"]


@dataclass(slots=True)
class ExtractedBlock:
    """Ordered semantic block extracted from a PDF document."""

    block_type: BlockType
    raw_text: str
    page_number: int
    heading_level: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExtractedPage:
    """Page-level extraction output including scanned-page signal."""

    page_number: int
    blocks: list[ExtractedBlock] = field(default_factory=list)
    has_tables: bool = False
    is_likely_scanned: bool = False
    layout_meta: dict[str, Any] = field(default_factory=dict)

    @property
    def raw_text(self) -> str:
        return "\n\n".join(b.raw_text for b in self.blocks if b.raw_text.strip())


@dataclass(slots=True)
class ExtractedDocument:
    """Complete structured representation emitted by PyMuPDFExtractor."""

    doc_type: Literal["pdf"]
    page_count: int
    pages: list[ExtractedPage] = field(default_factory=list)
    is_scanned: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
