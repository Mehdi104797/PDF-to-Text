"""FastAPI server for Persian-aware PDF-to-Text extraction."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse

from pdf_extractor import PyMuPDFExtractor, normalize_persian_text

PDF_MAGIC = b"%PDF-"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
SUPPORTED_INPUT_EXTS = {".pdf", ".doc", ".docx"}

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
INPUT_DIR = DATA_DIR / "input"
OUTPUT_DIR = DATA_DIR / "output"
INPUT_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="PDF to Text Extractor",
    version="0.1.0",
    description="Lossless Persian/English PDF text extraction with ToUnicode CMap repair.",
)

_WEB_INDEX = BASE_DIR / "web" / "index.html"
_EXTRACTOR = PyMuPDFExtractor()


def _safe_filename(name: str) -> str:
    return Path(name).name.strip() or "document.pdf"


def _resolve_in_dir(base: Path, filename: str) -> Path:
    safe_name = _safe_filename(filename)
    candidate = (base / safe_name).resolve()
    if candidate.parent != base.resolve() or not candidate.is_file():
        raise HTTPException(status_code=404, detail="فایل مورد نظر یافت نشد.")
    return candidate


_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _parse_page_spec(spec: str, total_pages: int) -> set[int]:
    """Parse expressions like '5-50', '50-', '-50', '1,3,10-15' into 1-based page numbers."""
    cleaned = spec.translate(_PERSIAN_DIGITS).strip()
    if not cleaned:
        return set()

    pages: set[int] = set()
    tokens = [t.strip() for t in re.split(r"[,،;]+", cleaned) if t.strip()]
    for token in tokens:
        t_low = token.lower().replace("تا", "-").replace("آخَر", "end").replace("آخر", "end").replace("اول", "1")
        if "-" in t_low:
            parts = [p.strip() for p in t_low.split("-", 1)]
            start_s, end_s = parts[0], parts[1]
            start = 1 if start_s in ("", "start") else int(start_s)
            end = total_pages if end_s in ("", "end") else int(end_s)
            if start > end:
                start, end = end, start
            start = max(1, start)
            end = min(total_pages, end)
            pages.update(range(start, end + 1))
        else:
            p = int(t_low)
            if 1 <= p <= total_pages:
                pages.add(p)
    return pages


@app.get("/", include_in_schema=False)
async def serve_ui() -> FileResponse:
    return FileResponse(_WEB_INDEX, media_type="text/html; charset=utf-8")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/extract")
async def extract_pdf(
    file: UploadFile = File(...),  # noqa: B008
    page_range: str = Form(default=""),
    exclude_pages: str = Form(default=""),
) -> dict[str, Any]:
    filename = _safe_filename(file.filename or "document.pdf")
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
    total_pages = extracted.page_count

    try:
        selected = (
            _parse_page_spec(page_range, total_pages)
            if page_range.strip()
            else set(range(1, total_pages + 1))
        )
        excluded = _parse_page_spec(exclude_pages, total_pages) if exclude_pages.strip() else set()
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="فرمت بازه یا حذف صفحات نامعتبر است. مثال معتبر: 5-50 یا 50- یا -50 یا 1,3,10-15",
        ) from exc

    selected -= excluded
    if not selected:
        raise HTTPException(
            status_code=400,
            detail="با توجه به بازه و صفحات حذف‌شده، هیچ صفحه‌ای برای استخراج باقی نماند.",
        )

    pages_out = []
    txt_chunks = []
    for page in extracted.pages:
        if page.page_number not in selected:
            continue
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
        txt_chunks.append(
            f"===== صفحه {page.page_number} از {total_pages} =====\n{raw}"
        )

    input_path = INPUT_DIR / filename
    output_filename = f"{Path(filename).stem}.txt"
    output_path = OUTPUT_DIR / output_filename
    input_path.write_bytes(data)
    output_path.write_text("\n\n".join(txt_chunks), encoding="utf-8")

    return {
        "filename": filename,
        "output_file": output_filename,
        "page_count": len(pages_out),
        "total_page_count": total_pages,
        "page_range": page_range.strip() or None,
        "exclude_pages": exclude_pages.strip() or None,
        "is_scanned": extracted.is_scanned,
        "metadata": extracted.metadata,
        "pages": pages_out,
    }


@app.get("/api/history")
def get_history() -> dict[str, Any]:
    entries: dict[str, dict[str, Any]] = {}

    for path in INPUT_DIR.iterdir():
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_INPUT_EXTS:
            continue
        stat = path.stat()
        stem = path.stem
        entry = entries.setdefault(
            stem,
            {
                "name": stem,
                "input_file": None,
                "input_size": None,
                "output_file": None,
                "output_size": None,
                "modified_ts": 0.0,
            },
        )
        entry["input_file"] = path.name
        entry["input_size"] = stat.st_size
        entry["modified_ts"] = max(entry["modified_ts"], stat.st_mtime)

    for path in OUTPUT_DIR.iterdir():
        if not path.is_file() or path.suffix.lower() != ".txt":
            continue
        stat = path.stat()
        stem = path.stem
        entry = entries.setdefault(
            stem,
            {
                "name": stem,
                "input_file": None,
                "input_size": None,
                "output_file": None,
                "output_size": None,
                "modified_ts": 0.0,
            },
        )
        entry["output_file"] = path.name
        entry["output_size"] = stat.st_size
        entry["modified_ts"] = max(entry["modified_ts"], stat.st_mtime)

    items = sorted(entries.values(), key=lambda x: x["modified_ts"], reverse=True)
    for item in items:
        ts = item.pop("modified_ts")
        item["modified_at"] = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()

    return {"items": items}


@app.get("/api/history/input/{filename}")
def download_input_file(filename: str) -> FileResponse:
    path = _resolve_in_dir(INPUT_DIR, filename)
    return FileResponse(path, filename=path.name)


@app.get("/api/history/output/{filename}")
def read_output_file(filename: str, download: bool = False) -> Any:
    path = _resolve_in_dir(OUTPUT_DIR, filename)
    if download:
        return FileResponse(path, filename=path.name, media_type="text/plain; charset=utf-8")
    return PlainTextResponse(
        path.read_text(encoding="utf-8", errors="replace"),
        media_type="text/plain; charset=utf-8",
    )
