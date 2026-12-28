"""FastAPI server for Persian-aware PDF-to-Text extraction."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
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


@app.get("/", include_in_schema=False)
async def serve_ui() -> FileResponse:
    return FileResponse(_WEB_INDEX, media_type="text/html; charset=utf-8")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/extract")
async def extract_pdf(file: UploadFile = File(...)) -> dict[str, Any]:  # noqa: B008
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

    pages_out = []
    txt_chunks = []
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
        txt_chunks.append(
            f"===== صفحه {page.page_number} از {extracted.page_count} =====\n{raw}"
        )

    input_path = INPUT_DIR / filename
    output_filename = f"{Path(filename).stem}.txt"
    output_path = OUTPUT_DIR / output_filename
    input_path.write_bytes(data)
    output_path.write_text("\n\n".join(txt_chunks), encoding="utf-8")

    return {
        "filename": filename,
        "output_file": output_filename,
        "page_count": extracted.page_count,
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
