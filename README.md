# PDF to Text Extractor (Persian & Multilingual)

سرویس سبک و آفلاین برای استخراج دقیق متن از فایل‌های **PDF** فارسی و انگلیسی، شامل:
- تعمیر در-حافظه فونت‌های فارسی Word (`B Lotus`, `B Badr`, `B Zar`, `Yagut` با `ToUnicode CMap` خراب) بدون نیاز به OCR
- بازسازی هندسی خطوط راست‌به‌چپ (`RTL`) با حفظ ارقام و پرانتزها
- تشخیص جدول‌ها و تبدیل به Markdown
- نرمال‌سازی غیرمخرب متن فارسی (`raw_text` + `normalized_text`)
- رابط وب فارسی صفحه‌به‌صفحه با جست‌وجو، پرش به صفحه و دانلود `.txt`

---

## ۱. ساخت محیط مجازی (`venv`) و نصب وابستگی‌ها

### در Windows (PowerShell):
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

### در Linux / macOS:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

---

## ۲. اجرای برنامه و رابط وب

```powershell
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

سپس در مرورگر باز کنید:
- رابط کاربری HTML: **`http://127.0.0.1:8000/`**
- مستندات API (Swagger): **`http://127.0.0.1:8000/docs`**

---

## ۳. استفاده از ماژول در پایتون

```python
from pathlib import Path
from pdf_extractor import PyMuPDFExtractor, normalize_persian_text

data = Path("sample.pdf").read_bytes()
doc = PyMuPDFExtractor().extract_bytes(data, filename="sample.pdf")

for page in doc.pages:
    print(f"--- صفحه {page.page_number} ---")
    print(normalize_persian_text(page.raw_text))
```

---

## ۴. ارسال به Git

```powershell
git add .
git commit -m "Initial commit: Persian PDF to Text extractor"
git branch -M main
git remote add origin <YOUR_REPO_URL>
git push -u origin main
```
