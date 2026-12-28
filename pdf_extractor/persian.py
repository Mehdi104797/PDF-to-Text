"""Non-destructive Persian text normalization helpers."""

from __future__ import annotations

import re

_CHAR_TRANSLATION = str.maketrans(
    {
        "\u064a": "\u06cc",  # ي -> ی
        "\u0649": "\u06cc",  # ى -> ی
        "\u0643": "\u06a9",  # ك -> ک
        "\u0629": "\u0647",  # ة -> ه
        "\u06c0": "\u0647",  # ۀ -> ه
        "\u0623": "\u0627",  # أ -> ا
        "\u0625": "\u0627",  # إ -> ا
        "\u0671": "\u0627",  # ٱ -> ا
        "\u0640": "",  # tatweel / kashida
        "\u06f0": "0",
        "\u06f1": "1",
        "\u06f2": "2",
        "\u06f3": "3",
        "\u06f4": "4",
        "\u06f5": "5",
        "\u06f6": "6",
        "\u06f7": "7",
        "\u06f8": "8",
        "\u06f9": "9",
        "\u0660": "0",
        "\u0661": "1",
        "\u0662": "2",
        "\u0663": "3",
        "\u0664": "4",
        "\u0665": "5",
        "\u0666": "6",
        "\u0667": "7",
        "\u0668": "8",
        "\u0669": "9",
        "\u00a0": " ",
        "\u2000": " ",
        "\u2001": " ",
        "\u2002": " ",
        "\u2003": " ",
        "\u2009": " ",
        "\u200a": " ",
        "\u202f": " ",
        "\u200b": "",
        "\u200e": "",
        "\u200f": "",
        "\ufeff": "",
    }
)

_DIACRITICS_RE = re.compile(r"[\u064b-\u065f\u0670\u06d6-\u06ed]")
_MULTI_ZWNJ_RE = re.compile(r"\u200c{2,}")
_SPACE_AROUND_ZWNJ_RE = re.compile(r"[ \t]*\u200c[ \t]*")
_INLINE_WHITESPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_PREFIX_SPACE_RE = re.compile(r"\b(ن?می)[ ]+(?=[آ-ی])")
_SUFFIX_SPACE_RE = re.compile(r"(?<=[آ-ی])[ ]+(های|ها|تر|ترین)\b")
_ZWNJ = "\u200c"


def normalize_persian_text(
    text: str,
    *,
    normalize_digits: bool = True,
    strip_diacritics: bool = True,
    normalize_zwnj: bool = True,
) -> str:
    """Normalize Persian/Arabic text while preserving readable structure and newlines."""
    if not text:
        return ""

    result = text.replace("\r\n", "\n").replace("\r", "\n")

    if normalize_digits:
        result = result.translate(_CHAR_TRANSLATION)
    else:
        letter_only = {
            k: v
            for k, v in _CHAR_TRANSLATION.items()
            if not (isinstance(v, str) and v.isdigit())
        }
        result = result.translate(letter_only)

    if strip_diacritics:
        result = _DIACRITICS_RE.sub("", result)

    if normalize_zwnj:
        result = _MULTI_ZWNJ_RE.sub(_ZWNJ, result)
        result = _SPACE_AROUND_ZWNJ_RE.sub(_ZWNJ, result)
        result = _PREFIX_SPACE_RE.sub(rf"\1{_ZWNJ}", result)
        result = _SUFFIX_SPACE_RE.sub(rf"{_ZWNJ}\1", result)

    lines = [_INLINE_WHITESPACE_RE.sub(" ", line).strip() for line in result.split("\n")]
    result = "\n".join(lines)
    result = _MULTI_NEWLINE_RE.sub("\n\n", result)
    return result.strip()
