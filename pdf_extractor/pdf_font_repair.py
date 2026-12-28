"""Lossless in-memory repair for Persian/Arabic PDFs with broken Word ToUnicode CMaps.

Many Iranian PDFs exported from Word 2007-2013 with legacy B-series fonts
(B Lotus, B Badr, B Zar, Yagut, etc.) contain corrupted `/ToUnicode` tables
while still keeping valid embedded TrueType `cmap` and `GSUB` tables.

This module:
1. Detects corrupted Arabic/Persian encoding emitted by `/ToUnicode`.
2. Rebuilds `/ToUnicode` purely from the font's embedded `cmap` + `GSUB` tables
   (zero OCR, zero external tools, zero modification of files on disk).
3. Reconstructs crisp RTL Persian lines from exact glyph bounding boxes, avoiding
   PyMuPDF's bidi reordering bugs and mid-word splits on legacy Word exports.
"""

from __future__ import annotations

import re
import struct
import unicodedata

import pymupdf

# Characters in the Arabic block that almost never appear in normal modern Persian text,
# yet dominate broken Word 2010 B-series ToUnicode outputs (e.g., ٲ ٷ ٶ ٸ ڂ ڃ ٴ ٵ ؾ ؿ ٝ ٜ).
_STANDARD_PERSIAN_EXTRA = frozenset("پچژکگی۰۱۲۳۴۵۶۷۸۹")
_ARABIC_SCRIPT_RE = re.compile(r"[\u0600-\u06FF\uFB50-\uFEFF]")
_LTR_RUN_RE = re.compile(r"[0-9A-Za-z]+(?:[/.\-][0-9A-Za-z]+)*")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")

# Mirror symmetric delimiters when walking visual RTL order into logical Python strings.
_RTL_BRACKET_MIRROR = str.maketrans("()[]{}«»<>", ")(][}{»«><")


def _count_suspicious_arabic_chars(text: str) -> tuple[int, int]:
    """Return (suspicious_count, arabic_script_count)."""
    arabic_count = 0
    suspicious = 0
    for ch in text:
        code = ord(ch)
        if (0x0600 <= code <= 0x06FF) or (0xFB50 <= code <= 0xFEFF):
            arabic_count += 1
            if ch in _STANDARD_PERSIAN_EXTRA:
                continue
            # Exclude standard Arabic harakat (064B..0652) so vocalized Quran/Hadith pages
            # are not misclassified as corrupted CMap encoding.
            if (0x0671 <= code <= 0x06D5) or (0x06EE <= code <= 0x06FF):
                suspicious += 1
    return suspicious, arabic_count


def has_corrupted_arabic_encoding(text: str, *, min_arabic_chars: int = 30) -> bool:
    """Return True when extracted Arabic/Persian text shows strong CMap corruption signs."""
    suspicious, arabic_count = _count_suspicious_arabic_chars(text)
    if arabic_count < min_arabic_chars:
        return False
    return (suspicious / arabic_count) >= 0.12


def is_predominantly_rtl(text: str) -> bool:
    """Return True when at least 40% of alphabetic characters belong to Arabic/Persian script."""
    rtl = 0
    latin = 0
    for ch in text:
        code = ord(ch)
        if (0x0600 <= code <= 0x06FF) or (0xFB50 <= code <= 0xFEFF):
            rtl += 1
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            latin += 1
    total = rtl + latin
    if total == 0:
        return False
    return (rtl / total) >= 0.4


def _parse_ttf_tables(data: bytes) -> dict[str, bytes]:
    if len(data) < 12:
        return {}
    _sfnt, num_tables = struct.unpack(">IH", data[:6])
    tables: dict[str, bytes] = {}
    for i in range(num_tables):
        off = 12 + i * 16
        if off + 16 > len(data):
            break
        tag = data[off : off + 4].decode("latin1", errors="replace")
        _csum, t_off, t_len = struct.unpack(">III", data[off + 4 : off + 16])
        if t_off + t_len <= len(data):
            tables[tag] = data[t_off : t_off + t_len]
    return tables


def _parse_cmap_gid_to_unicode(cmap_data: bytes) -> dict[int, int]:
    """Parse TrueType Format 4 cmap keeping ASCII digits/punctuation intact for RTL stability."""
    if len(cmap_data) < 4:
        return {}
    _ver, num_sub = struct.unpack(">HH", cmap_data[:4])
    best_off: int | None = None
    best_score = -1
    for i in range(num_sub):
        entry_off = 4 + i * 8
        if entry_off + 8 > len(cmap_data):
            break
        plat, enc, off = struct.unpack(">HHI", cmap_data[entry_off : entry_off + 8])
        if off + 2 > len(cmap_data):
            continue
        fmt = struct.unpack(">H", cmap_data[off : off + 2])[0]
        if fmt != 4:
            continue
        if plat == 3 and enc == 1:
            score = 3
        elif plat == 0:
            score = 2
        elif plat == 3 and enc == 10:
            score = 1
        else:
            score = 0
        if score > best_score:
            best_score = score
            best_off = off

    if best_off is None:
        return {}

    sub = cmap_data[best_off:]
    if len(sub) < 16:
        return {}
    _fmt, _length, _lang, seg_count_x2 = struct.unpack(">HHHH", sub[:8])
    seg_count = seg_count_x2 // 2
    end_off = 14
    start_off = end_off + seg_count_x2 + 2
    delta_off = start_off + seg_count_x2
    range_off = delta_off + seg_count_x2
    if range_off + seg_count_x2 > len(sub):
        return {}

    end_codes = struct.unpack(f">{seg_count}H", sub[end_off : end_off + seg_count_x2])
    start_codes = struct.unpack(f">{seg_count}H", sub[start_off : start_off + seg_count_x2])
    id_deltas = struct.unpack(f">{seg_count}h", sub[delta_off : delta_off + seg_count_x2])
    id_range_offsets = struct.unpack(f">{seg_count}H", sub[range_off : range_off + seg_count_x2])

    gid_to_uni: dict[int, int] = {}
    for i in range(seg_count):
        s_code, e_code = start_codes[i], end_codes[i]
        if s_code == 0xFFFF and e_code == 0xFFFF:
            break
        delta, ro = id_deltas[i], id_range_offsets[i]
        for cp in range(s_code, e_code + 1):
            if ro == 0:
                gid = (cp + delta) & 0xFFFF
            else:
                addr = range_off + i * 2 + ro + (cp - s_code) * 2
                if addr + 2 > len(sub):
                    continue
                gid = struct.unpack(">H", sub[addr : addr + 2])[0]
                if gid != 0:
                    gid = (gid + delta) & 0xFFFF
            if gid == 0:
                continue
            if gid not in gid_to_uni:
                gid_to_uni[gid] = cp
                continue
            old = gid_to_uni[gid]
            # Preserve ASCII digits/punctuation so RTL bidi never reverses page numbers (13 vs 31).
            if 0x0020 <= old <= 0x007E:
                continue
            if 0x0020 <= cp <= 0x007E:
                gid_to_uni[gid] = cp
            elif (0x0600 <= cp <= 0x06FF) and not (0x0600 <= old <= 0x06FF):
                gid_to_uni[gid] = cp
            elif (0xFB50 <= old <= 0xFEFF) and not (0xFB50 <= cp <= 0xFEFF):
                gid_to_uni[gid] = cp
    return gid_to_uni


def _parse_coverage(data: bytes, off: int) -> list[int]:
    if off + 4 > len(data):
        return []
    fmt, count = struct.unpack(">HH", data[off : off + 4])
    if fmt == 1:
        end = off + 4 + count * 2
        if end > len(data):
            return []
        return list(struct.unpack(f">{count}H", data[off + 4 : end]))
    if fmt == 2:
        glyphs: list[int] = []
        for i in range(count):
            entry = off + 4 + i * 6
            if entry + 6 > len(data):
                break
            start_g, end_g, _ = struct.unpack(">HHH", data[entry : entry + 6])
            glyphs.extend(range(start_g, end_g + 1))
        return glyphs
    return []


def build_gid_to_canonical_text(
    ttf_bytes: bytes,
    *,
    reverse_arabic_ligatures: bool = True,
) -> dict[int, str]:
    """Reconstruct GID -> canonical Unicode text from embedded TTF cmap + GSUB tables."""
    tables = _parse_ttf_tables(ttf_bytes)
    cmap_map = _parse_cmap_gid_to_unicode(tables["cmap"]) if "cmap" in tables else {}

    gid_to_text: dict[int, str] = {}
    for gid, cp in cmap_map.items():
        if 0xE000 <= cp <= 0xF8FF:
            continue
        if 0xFB50 <= cp <= 0xFEFF:
            txt = unicodedata.normalize("NFKC", chr(cp))
        else:
            txt = chr(cp)
        gid_to_text[gid] = txt

    if "GSUB" in tables:
        gsub = tables["GSUB"]
        if len(gsub) >= 10:
            lookup_list_off = struct.unpack(">H", gsub[8:10])[0]
            if lookup_list_off + 2 <= len(gsub):
                lookup_count = struct.unpack(">H", gsub[lookup_list_off : lookup_list_off + 2])[0]
                off_end = lookup_list_off + 2 + lookup_count * 2
                lookup_offsets = (
                    struct.unpack(f">{lookup_count}H", gsub[lookup_list_off + 2 : off_end])
                    if off_end <= len(gsub)
                    else ()
                )
                single_edges: list[tuple[int, int]] = []
                lig_edges: list[tuple[tuple[int, ...], int]] = []

                for l_rel in lookup_offsets:
                    l_off = lookup_list_off + l_rel
                    if l_off + 6 > len(gsub):
                        continue
                    l_type, _flag, sub_count = struct.unpack(">HHH", gsub[l_off : l_off + 6])
                    sub_end = l_off + 6 + sub_count * 2
                    if sub_end > len(gsub):
                        continue
                    sub_offsets = struct.unpack(f">{sub_count}H", gsub[l_off + 6 : sub_end])
                    for s_rel in sub_offsets:
                        s_off = l_off + s_rel
                        eff_type = l_type
                        if eff_type == 7:
                            if s_off + 8 > len(gsub):
                                continue
                            _ef, eff_type, eoff = struct.unpack(">HHI", gsub[s_off : s_off + 8])
                            s_off += eoff
                        if eff_type == 1 and s_off + 6 <= len(gsub):
                            fmt, cov_rel = struct.unpack(">HH", gsub[s_off : s_off + 4])
                            cov = _parse_coverage(gsub, s_off + cov_rel)
                            if fmt == 1:
                                delta = struct.unpack(">h", gsub[s_off + 4 : s_off + 6])[0]
                                for g in cov:
                                    single_edges.append((g, (g + delta) & 0xFFFF))
                            elif fmt == 2:
                                cnt = struct.unpack(">H", gsub[s_off + 4 : s_off + 6])[0]
                                end_s = s_off + 6 + cnt * 2
                                if end_s <= len(gsub):
                                    subs = struct.unpack(f">{cnt}H", gsub[s_off + 6 : end_s])
                                    single_edges.extend(zip(cov, subs, strict=False))
                        elif eff_type == 4 and s_off + 6 <= len(gsub):
                            fmt, cov_rel, set_count = struct.unpack(">HHH", gsub[s_off : s_off + 6])
                            if fmt != 1:
                                continue
                            cov = _parse_coverage(gsub, s_off + cov_rel)
                            set_end = s_off + 6 + set_count * 2
                            if set_end > len(gsub):
                                continue
                            set_offs = struct.unpack(f">{set_count}H", gsub[s_off + 6 : set_end])
                            for first_g, set_rel in zip(cov, set_offs, strict=False):
                                set_off = s_off + set_rel
                                if set_off + 2 > len(gsub):
                                    continue
                                lig_count = struct.unpack(">H", gsub[set_off : set_off + 2])[0]
                                lig_end = set_off + 2 + lig_count * 2
                                if lig_end > len(gsub):
                                    continue
                                lig_offs = struct.unpack(
                                    f">{lig_count}H",
                                    gsub[set_off + 2 : lig_end],
                                )
                                for lig_rel in lig_offs:
                                    lig_off = set_off + lig_rel
                                    if lig_off + 4 > len(gsub):
                                        continue
                                    lig_gid, comp_count = struct.unpack(
                                        ">HH",
                                        gsub[lig_off : lig_off + 4],
                                    )
                                    comp_end = lig_off + 4 + max(0, comp_count - 1) * 2
                                    if comp_count < 2 or comp_end > len(gsub):
                                        continue
                                    comps = struct.unpack(
                                        f">{comp_count - 1}H",
                                        gsub[lig_off + 4 : comp_end],
                                    )
                                    lig_edges.append(((first_g, *comps), lig_gid))

                # Propagate base -> positional -> ligature mappings to fixed point.
                changed = True
                iters = 0
                while changed and iters < 10:
                    changed = False
                    iters += 1
                    for src, dst in single_edges:
                        if src in gid_to_text and dst not in gid_to_text:
                            gid_to_text[dst] = gid_to_text[src]
                            changed = True
                    for srcs, dst in lig_edges:
                        if dst not in gid_to_text and all(g in gid_to_text for g in srcs):
                            gid_to_text[dst] = "".join(gid_to_text[g] for g in srcs)
                            changed = True

    if reverse_arabic_ligatures:
        fixed: dict[int, str] = {}
        for gid, txt in gid_to_text.items():
            # Multi-char Arabic ligatures (e.g., لا, لأ, الله) must be reversed in ToUnicode
            # so PyMuPDF's internal RTL character handling yields logical order (لا, الله).
            if len(txt) > 1 and all(0x0600 <= ord(c) <= 0x06FF for c in txt):
                txt = txt[::-1]
            fixed[gid] = txt
        return fixed
    return gid_to_text


def build_tounicode_cmap_bytes(gid_to_text: dict[int, str]) -> bytes:
    """Serialize GID -> Unicode text as a valid Adobe ToUnicode CMap stream."""
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    items = [(g, t) for g, t in sorted(gid_to_text.items()) if 0 <= g <= 0xFFFF and t]
    for i in range(0, len(items), 100):
        chunk = items[i : i + 100]
        lines.append(f"{len(chunk)} beginbfchar")
        for gid, txt in chunk:
            lines.append(f"<{gid:04X}> <{txt.encode('utf-16-be').hex().upper()}>")
        lines.append("endbfchar")
    lines.extend(["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"])
    return "\n".join(lines).encode("ascii")


def _tounicode_looks_corrupted(existing_cmap_text: str) -> bool:
    """Detect Word 2010 broken bfrange maps mapping sequential GIDs onto 064B..06CD."""
    # Sample mapped codepoints from beginbfchar / beginbfrange target entries.
    mapped_cps: list[int] = []
    range_pat = r"<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f]{4})>"
    for match in re.finditer(range_pat, existing_cmap_text):
        src_start = int(match.group(1), 16)
        src_end = int(match.group(2), 16)
        dst_start = int(match.group(3), 16)
        span = src_end - src_start + 1
        # Wide sequential ranges across Arabic letters/diacritics indicate Word 2010 CMap bug.
        if span >= 8 and 0x0620 <= dst_start <= 0x06D5:
            return True
        for k in range(min(span, 20)):
            mapped_cps.append(dst_start + k)
    if not mapped_cps:
        return False
    sample_text = "".join(chr(cp) for cp in mapped_cps if cp <= 0xFFFF)
    suspicious, arabic = _count_suspicious_arabic_chars(sample_text)
    return arabic >= 6 and (suspicious / arabic) >= 0.2


def repair_pdf_tounicode_in_memory(doc: pymupdf.Document) -> tuple[pymupdf.Document, int]:
    """Repair corrupted Type0 Identity-H Arabic/Persian ToUnicode CMaps in memory.

    Returns (active_document, repaired_font_count). If no fonts required repair,
    returns the original document unchanged with count 0.
    """
    seen_xrefs: set[int] = set()
    repaired_count = 0

    for page_idx in range(doc.page_count):
        for font_entry in doc[page_idx].get_fonts(full=True):
            xref, ext, ftype, _basefont, _name, enc, *_ = font_entry
            if xref in seen_xrefs or ftype != "Type0" or enc != "Identity-H" or ext != "ttf":
                continue
            seen_xrefs.add(xref)

            tu_key = doc.xref_get_key(xref, "ToUnicode")
            if tu_key[0] != "xref":
                continue
            tu_xref = int(tu_key[1].split()[0])
            existing_bytes = doc.xref_stream(tu_xref)
            existing_text = (
                existing_bytes.decode("latin1", errors="replace") if existing_bytes else ""
            )
            if not _tounicode_looks_corrupted(existing_text):
                continue

            _fname, _fext, _ftype, ttf_buf = doc.extract_font(xref)
            if not ttf_buf:
                continue

            gid_map = build_gid_to_canonical_text(ttf_buf, reverse_arabic_ligatures=True)
            has_arabic = any(
                any(0x0600 <= ord(c) <= 0x06FF for c in val)
                for val in gid_map.values()
            )
            if not has_arabic:
                continue

            doc.update_stream(tu_xref, build_tounicode_cmap_bytes(gid_map))
            repaired_count += 1

    if repaired_count == 0:
        return doc, 0

    # Reload via in-memory bytes so MuPDF drops cached glyph-to-Unicode lookup tables.
    repaired_bytes = doc.tobytes()
    doc.close()
    return pymupdf.open(stream=repaired_bytes, filetype="pdf"), repaired_count


def _is_diacritic(ch: str) -> bool:
    return len(ch) == 1 and (0x064B <= ord(ch) <= 0x065F or ord(ch) == 0x0670)


def _rect_overlap_ratio(
    block_bbox: tuple[float, float, float, float],
    table_bbox: tuple[float, float, float, float],
) -> float:
    bx0, by0, bx1, by1 = block_bbox
    tx0, ty0, tx1, ty1 = table_bbox
    ix0 = max(bx0, tx0)
    iy0 = max(by0, ty0)
    ix1 = min(bx1, tx1)
    iy1 = min(by1, ty1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    area = max((bx1 - bx0) * (by1 - by0), 1e-6)
    return ((ix1 - ix0) * (iy1 - iy0)) / area


def _flip_ltr_runs(text: str) -> str:
    return _LTR_RUN_RE.sub(lambda m: m.group(0)[::-1], text)


def extract_rtl_text_blocks(
    page: pymupdf.Page,
    *,
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, str, float, bool]]:
    """Reconstruct RTL paragraph blocks from exact glyph geometry.

    Returns tuples of (y0, x0, raw_text, max_font_size, is_bold).
    """
    raw = page.get_text("rawdict", flags=0)
    # (origin_y, x0, x1, size, is_bold, char)
    glyphs: list[tuple[float, float, float, float, bool, str]] = []

    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        bbox = tuple(float(v) for v in block.get("bbox", (0, 0, 0, 0)))
        if any(_rect_overlap_ratio(bbox, tb) >= 0.5 for tb in table_bboxes):
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                sz = float(span.get("size", 11.0))
                is_bold = bool(int(span.get("flags", 0)) & 16)
                origin_y = float(span.get("origin", (0.0, 0.0))[1])
                for ch_obj in span.get("chars", []):
                    c = ch_obj.get("c", "")
                    if not c or c in {"\r", "\n"}:
                        continue
                    if any(0xE000 <= ord(cc) <= 0xF8FF for cc in c):
                        continue
                    cx0, _cy0, cx1, _cy1 = ch_obj["bbox"]
                    glyphs.append((origin_y, float(cx0), float(cx1), sz, is_bold, c))

    if not glyphs:
        return []

    # Estimate page body font size so superscript footnote numbers stay inline with their line.
    sizes = sorted(g[3] for g in glyphs if g[5].strip())
    body_sz = sizes[len(sizes) // 2] if sizes else 11.0

    # Group glyphs into visual lines sorted top-to-bottom.
    glyphs.sort(key=lambda g: (g[0], -g[2]))
    lines: list[list[tuple[float, float, float, float, bool, str]]] = []
    for g in glyphs:
        oy, _x0, _x1, sz, _bold, _ch = g
        placed = False
        if lines:
            ref_oy = lines[-1][0][0]
            ref_sz = lines[-1][0][3]
            is_superscript = sz < body_sz * 0.78 and oy < ref_oy and (ref_oy - oy) <= ref_sz * 0.85
            if abs(oy - ref_oy) <= max(3.5, ref_sz * 0.42) or is_superscript:
                lines[-1].append(g)
                placed = True
        if not placed:
            lines.append([g])

    # Convert each visual line into clean logical RTL text.
    parsed_lines: list[tuple[float, float, str, float, bool]] = []
    for line in lines:
        line.sort(key=lambda g: -((g[1] + g[2]) / 2.0))
        tokens: list[tuple[bool, str]] = []
        prev_x0: float | None = None
        prev_sz = line[0][3]
        max_sz = 0.0
        any_bold = False
        min_x0 = min(g[1] for g in line)
        y_line = line[0][0]

        for _oy, x0, x1, sz, is_bold, ch in line:
            if ch == " ":
                if tokens and not tokens[-1][0]:
                    tokens.append((True, " "))
                prev_x0 = None
                continue
            max_sz = max(max_sz, sz)
            any_bold = any_bold or is_bold
            if _is_diacritic(ch):
                tokens.append((False, ch))
                continue
            if prev_x0 is not None:
                gap = prev_x0 - x1
                if gap > max(2.0, prev_sz * 0.25):
                    if tokens and not tokens[-1][0]:
                        tokens.append((True, " "))
            tokens.append((False, ch))
            prev_x0 = x0
            prev_sz = sz

        text = _MULTI_SPACE_RE.sub(" ", "".join(t[1] for t in tokens)).strip()
        if not text:
            continue
        text = text.translate(_RTL_BRACKET_MIRROR)
        text = _flip_ltr_runs(text)
        # Fix common Word B-series duplicate alef preceding Allah ligature.
        text = text.replace("االله", "الله")
        parsed_lines.append((y_line, min_x0, text, max_sz, any_bold))

    if not parsed_lines:
        return []

    # Group consecutive lines into paragraph blocks based on font change or vertical spacing.
    blocks: list[tuple[float, float, str, float, bool]] = []
    cur_lines = [parsed_lines[0][2]]
    cur_y0 = parsed_lines[0][0]
    cur_x0 = parsed_lines[0][1]
    cur_prev_y = parsed_lines[0][0]
    cur_max_sz = parsed_lines[0][3]
    cur_bold = parsed_lines[0][4]

    for y_line, x0, text, max_sz, is_bold in parsed_lines[1:]:
        v_gap = y_line - cur_prev_y
        style_changed = (abs(max_sz - cur_max_sz) >= 1.2) or (
            is_bold != cur_bold and len(text) < 120
        )
        new_para = v_gap > max(cur_max_sz * 2.1, 22.0) or style_changed
        if new_para:
            blocks.append((cur_y0, cur_x0, "\n".join(cur_lines), cur_max_sz, cur_bold))
            cur_lines = [text]
            cur_y0 = y_line
            cur_x0 = x0
            cur_max_sz = max_sz
            cur_bold = is_bold
        else:
            cur_lines.append(text)
            cur_x0 = min(cur_x0, x0)
            cur_max_sz = max(cur_max_sz, max_sz)
        cur_prev_y = y_line

    blocks.append((cur_y0, cur_x0, "\n".join(cur_lines), cur_max_sz, cur_bold))
    return blocks
