"""FastAPI server for Persian-aware PDF-to-Text extraction."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from pdf_extractor import PyMuPDFExtractor, normalize_persian_text

PDF_MAGIC = b"%PDF-"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB

app = FastAPI(
    title="PDF to Text Extractor",
    version="0.1.0",
    description="Lossless Persian/English PDF text extraction with ToUnicode CMap repair.",
)

_WEB_INDEX = Path(__file__).parent / "web" / "index.html"
_EXTRACTOR = PyMuPDFExtractor()


@app.get("/", include_in_schema=False)
async def serve_ui() -> FileResponse:
    return FileResponse(_WEB_INDEX, media_type="text/html; charset=utf-8")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/extract")
async def extract_pdf(file: UploadFile = File(...)) -> dict[str, Any]:  # noqa: B008
    filename = file.filename or "document.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="فقط فایل PDF پشتیبانی می‌شود.")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="فایل آپلودشده خالی است.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="حجم فایل بیش از ۵۰ مگابایت است.")
    if not data.startswith(PDF_MAGIC):
        raise HTTPException(status_code=415, detail="محتوای فایل با فرمت PDF مطابقت ندارد.")

    extracted = _EXTRACTOR.extract_bytes(data, filename=filename)

    pages_out = []
    for page in extracted.pages:
        raw = page.raw_text
        pages_out.append(
            {
                "page_number": page.page_number,
                "raw_text": raw,
                "normalized_text": normalize_persian_text(raw),
                "has_tables": page.has_tables,
                "is_likely_scanned": page.is_likely_scanned,
            }
        )

    return {
        "filename": filename,
        "page_count": extracted.page_count,
        "is_scanned": extracted.is_scanned,
        "metadata": extracted.metadata,
        "pages": pages_out,
    }
