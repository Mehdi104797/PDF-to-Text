"""PDF-to-Text extraction package with Persian ToUnicode CMap repair."""

from pdf_extractor.base import ExtractedBlock, ExtractedDocument, ExtractedPage
from pdf_extractor.pdf_pymupdf import PyMuPDFExtractor
from pdf_extractor.persian import normalize_persian_text

__all__ = [
    "ExtractedBlock",
    "ExtractedDocument",
    "ExtractedPage",
    "PyMuPDFExtractor",
    "normalize_persian_text",
]
