"""محللات المستندات المدمجة (PDF, DOCX, XLSX, CSV, TXT, JSON) والتصنيف الذكي للشواهد."""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def extract_text_from_bytes(file_name: str, data: bytes) -> str:
    """استخراج النص من ملفات Word وExcel وPDF والنصوص دون الحاجة لمكتبات خارجية هشة."""
    ext = Path(file_name).suffix.lower()
    if ext in {".txt", ".md", ".csv", ".json", ".log", ".html", ".htm"}:
        for enc in ("utf-8-sig", "utf-8", "cp1256", "latin-1"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    if ext == ".docx":
        return _extract_docx(data)

    if ext == ".xlsx":
        return _extract_xlsx(data)

    if ext == ".pdf":
        return _extract_pdf(data)

    if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
        return f"[ملف صورة: {file_name}، الحجم: {len(data)} بايت]"

    return ""


def _extract_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if "word/document.xml" not in zf.namelist():
                return ""
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        paragraphs: list[str] = []
        for p in root.iter():
            if p.tag.endswith("}p"):
                texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
                line = "".join(texts).strip()
                if line:
                    paragraphs.append(line)
        return "\n".join(paragraphs)
    except Exception:
        return ""


def _extract_xlsx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                s_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in s_root.iter():
                    if si.tag.endswith("}si"):
                        parts = [t.text for t in si.iter() if t.tag.endswith("}t") and t.text]
                        shared_strings.append("".join(parts))

            sheet_names = sorted(
                n for n in zf.namelist()
                if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            )
            lines: list[str] = []
            for sname in sheet_names:
                w_root = ET.fromstring(zf.read(sname))
                for row in w_root.iter():
                    if row.tag.endswith("}row"):
                        row_vals: list[str] = []
                        for c in row:
                            if not c.tag.endswith("}c"):
                                continue
                            ctype = c.attrib.get("t", "")
                            val = ""
                            for child in c:
                                if child.tag.endswith("}v") and child.text is not None:
                                    if ctype == "s":
                                        idx = int(child.text)
                                        val = shared_strings[idx] if 0 <= idx < len(shared_strings) else child.text
                                    else:
                                        val = child.text
                                elif child.tag.endswith("}is"):
                                    val = "".join(t.text for t in child.iter() if t.tag.endswith("}t") and t.text)
                            if val:
                                row_vals.append(val)
                        if row_vals:
                            lines.append(" | ".join(row_vals))
            return "\n".join(lines)
    except Exception:
        return ""


def _extract_pdf(data: bytes) -> str:
    """استخراج نصي مدمج لملفات PDF (يدعم التدفقات غير المضغوطة ومضغوطة FlateDecode)."""
    chunks: list[str] = []
    # 1. استخراج النصوص المباشرة بين الأقواس
    raw_streams = re.findall(rb"stream[\r\n]+(.*?)[\r\n]+endstream", data, flags=re.DOTALL)
    candidates = [data] + raw_streams
    for stream in candidates:
        decompressed = stream
        try:
            decompressed = zlib.decompress(stream)
        except Exception:
            pass
        # استخراج سلاسل UTF-16BE أو النصوص العادية في أوامر Tj / TJ
        for match in re.findall(rb"\(([^()]{2,500})\)\s*Tj", decompressed):
            decoded = _decode_pdf_bytes(match)
            if decoded:
                chunks.append(decoded)
        for arr in re.findall(rb"\[(.*?)\]\s*TJ", decompressed, flags=re.DOTALL):
            parts = [_decode_pdf_bytes(m) for m in re.findall(rb"\(([^()]{1,400})\)", arr)]
            joined = "".join(p for p in parts if p)
            if joined.strip():
                chunks.append(joined.strip())

    # 2. إذا كان PDF يعتمد على خطوط عربية برموز مخصصة ولم تُستخرج حروف مفهومة، نستخرج سلاسل UTF-16BE/ASCII المقروءة
    text = "\n".join(dict.fromkeys(c.strip() for c in chunks if len(c.strip()) >= 2))
    if len(text) < 20:
        utf_matches = re.findall(rb"[\x20-\x7E]{4,}", data)
        readable = [m.decode("ascii", errors="ignore") for m in utf_matches if not m.startswith((b"obj", b"endobj", b"xref"))]
        if readable:
            text = "\n".join(readable[:150])
    return text


def _decode_pdf_bytes(raw: bytes) -> str:
    raw = raw.replace(rb"\(", b"(").replace(rb"\)", b")").replace(rb"\\", b"\\")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="ignore")
    for enc in ("utf-8", "cp1256", "latin-1"):
        try:
            s = raw.decode(enc)
            if any(ch.isalpha() or "\u0600" <= ch <= "\u06FF" for ch in s):
                return s
        except UnicodeDecodeError:
            continue
    return ""


def suggest_evidence_category(file_name: str, extracted_text: str) -> str:
    """تصنيف تلقائي مقترح للشاهد اعتماداً على الاسم والمحتوى."""
    haystack = f"{file_name} {extracted_text[:1500]}".lower()
    rules = [
        ("محاضر الاجتماعات", ["محضر", "اجتماع", "جلسة", "لجنة", "فريق التقويم", "meeting", "minutes"]),
        ("الخطط التشغيلية والتحسين", ["خطة", "تشغيلية", "تحسين", "pdca", "استراتيجية", "plan"]),
        ("نتائج الطلاب والاختبارات", ["نتائج", "درجات", "اختبار", "نافس", "تحصيل", "قدرات", "تحصيلي", "score", "grades"]),
        ("استبيانات رضا المستفيدين", ["استبانة", "استبيان", "استطلاع", "رضا", "أولياء", "المتعلم", "survey"]),
        ("ملفات إنجاز المعلمين", ["ملف إنجاز", "معلم", "زيارة صفية", "ملاحظة صفية", "درس", "تطوير مهني", "رخصة"]),
        ("سجلات المتابعة والأمن والسلامة", ["سجل", "متابعة", "إخلاء", "أمن", "سلامة", "صيانة", "انضباط", "حضور"]),
    ]
    for category, keywords in rules:
        if any(k in haystack for k in keywords):
            return category
    ext = Path(file_name).suffix.lower()
    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        return "صور وتوثيق ميداني"
    if ext in {".xlsx", ".csv"}:
        return "جداول وبيانات إحصائية"
    return "تقارير ووثائق مؤسسية"


def parse_official_framework_payload(file_name: str, data: bytes, default_doc: str, default_ver: str) -> list[dict[str, Any]]:
    """
    تحويل ملف رسمي (JSON أو CSV أو نص منظم) إلى بنية هرمية:
    [{domain_code, domain_name, standard_code, standard_name, indicator_code, indicator_text, source_document, source_version, source_page, applies_to}]
    """
    ext = Path(file_name).suffix.lower()
    text = extract_text_from_bytes(file_name, data)
    rows: list[dict[str, Any]] = []

    if ext == ".json":
        obj = json.loads(text)
        items = obj if isinstance(obj, list) else obj.get("indicators", [])
        for it in items:
            rows.append({
                "domain_code": str(it.get("domain_code", "1")).strip(),
                "domain_name": str(it.get("domain_name", "مجال مستورد")).strip(),
                "standard_code": str(it.get("standard_code", "1-1")).strip(),
                "standard_name": str(it.get("standard_name", "معيار مستورد")).strip(),
                "indicator_code": str(it.get("indicator_code", "")).strip(),
                "indicator_text": str(it.get("indicator_text", "")).strip(),
                "practices": str(it.get("practices", "")).strip(),
                "verification_requirements": str(it.get("verification_requirements", "")).strip(),
                "measurement_tools": str(it.get("measurement_tools", "")).strip(),
                "source_document": str(it.get("source_document", default_doc)).strip(),
                "source_version": str(it.get("source_version", default_ver)).strip(),
                "source_page": it.get("source_page"),
                "applies_to_school_types": str(it.get("applies_to_school_types", "الكل")).strip(),
            })
        return [r for r in rows if r["indicator_code"] and r["indicator_text"]]

    if ext == ".csv":
        reader = csv.DictReader(io.StringIO(text))
        for it in reader:
            code = (it.get("indicator_code") or it.get("رمز المؤشر") or "").strip()
            ind_text = (it.get("indicator_text") or it.get("المؤشر") or "").strip()
            if not (code and ind_text):
                continue
            page_raw = (it.get("source_page") or it.get("الصفحة") or "").strip()
            rows.append({
                "domain_code": (it.get("domain_code") or it.get("رمز المجال") or "1").strip(),
                "domain_name": (it.get("domain_name") or it.get("المجال") or "مجال مستورد").strip(),
                "standard_code": (it.get("standard_code") or it.get("رمز المعيار") or "1-1").strip(),
                "standard_name": (it.get("standard_name") or it.get("المعيار") or "معيار مستورد").strip(),
                "indicator_code": code,
                "indicator_text": ind_text,
                "practices": (it.get("practices") or it.get("الممارسات") or "").strip(),
                "verification_requirements": (it.get("verification_requirements") or it.get("متطلبات التحقق") or "").strip(),
                "measurement_tools": (it.get("measurement_tools") or it.get("أدوات القياس") or "").strip(),
                "source_document": (it.get("source_document") or default_doc).strip(),
                "source_version": (it.get("source_version") or default_ver).strip(),
                "source_page": int(page_raw) if page_raw.isdigit() else None,
                "applies_to_school_types": (it.get("applies_to_school_types") or "الكل").strip(),
            })
        return rows

    # استخراج من النص المنظم (PDF / DOCX / TXT) عبر مطابقة أكواد مثل (1-1-1-1) أو 1.1.1
    current_domain = ("1", "مجال مستورد من الدليل الرسمي")
    current_standard = ("1-1", "معيار مستورد من الدليل الرسمي")
    for line in text.splitlines():
        clean = line.strip()
        if not clean:
            continue
        if clean.startswith("المجال:"):
            current_domain = (current_domain[0], clean.replace("المجال:", "").strip())
            continue
        if clean.startswith("المعيار:"):
            current_standard = (current_standard[0], clean.replace("المعيار:", "").strip())
            continue
        m = re.match(r"^\(?(\d+-\d+-\d+-\d+|\d+\.\d+\.\d+)\)?\s*[:\-]?\s*(.+)$", clean)
        if m:
            rows.append({
                "domain_code": current_domain[0],
                "domain_name": current_domain[1],
                "standard_code": current_standard[0],
                "standard_name": current_standard[1],
                "indicator_code": m.group(1),
                "indicator_text": m.group(2).strip(),
                "practices": "",
                "verification_requirements": "",
                "measurement_tools": "",
                "source_document": default_doc,
                "source_version": default_ver,
                "source_page": None,
                "applies_to_school_types": "الكل",
            })
    return rows
