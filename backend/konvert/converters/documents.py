"""Document, Office, PDF, HTML, and Markdown converters (Priority 1)."""

from __future__ import annotations

import html as html_lib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from ..engines import detect_engines, subprocess_kwargs
from .graph import ConversionCancelled, ConversionGraph, ProgressCallback

# Office COM applications must not be invoked concurrently from multiple threads.
COM_LOCK = threading.Lock()

_WORD_FORMAT_CODES: dict[str, int] = {
    "doc": 0,
    "txt": 2,
    "rtf": 6,
    "html": 8,
    "docx": 16,
    "odt": 23,
}

_PRINT_CSS = """
@page { size: auto; margin: 16mm; }
body {
  font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
  font-size: 11pt;
  line-height: 1.55;
  color: #18211d;
  max-width: 100%;
  margin: 0;
}
h1, h2, h3, h4 { line-height: 1.2; color: #101714; margin: 1.2em 0 0.45em; }
h1 { font-size: 20pt; border-bottom: 1px solid #d5ddd9; padding-bottom: 6px; }
h2 { font-size: 15pt; }
h3 { font-size: 12.5pt; }
p { margin: 0 0 0.7em; }
pre {
  background: #f3f6f4;
  border: 1px solid #d7dfdb;
  border-radius: 6px;
  padding: 10px 12px;
  font-family: "Cascadia Mono", Consolas, monospace;
  font-size: 9.5pt;
  white-space: pre-wrap;
  word-break: break-word;
}
code {
  font-family: "Cascadia Mono", Consolas, monospace;
  font-size: 0.92em;
  background: #f3f6f4;
  padding: 1px 4px;
  border-radius: 3px;
}
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 9.5pt; }
th, td { border: 1px solid #cbd5d0; padding: 6px 8px; text-align: left; }
th { background: #edf3f0; font-weight: 600; }
blockquote { border-left: 3px solid #2e8b57; margin: 0.8em 0; padding: 0.2em 1em; color: #3a4741; }
img { max-width: 100%; height: auto; }
"""


def _wrap_html_doc(body_html: str, title: str = "Document") -> str:
    safe_title = html_lib.escape(title)
    return (
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{safe_title}</title><style>{_PRINT_CSS}</style></head>"
        f"<body>{body_html}</body></html>"
    )


def _read_text_auto(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _md_to_html_body(md_text: str) -> str:
    try:
        from markdown_it import MarkdownIt

        md = MarkdownIt("commonmark", {"html": True, "typographer": False}).enable("table").enable("strikethrough")
        return md.render(md_text)
    except Exception:
        return f"<pre>{html_lib.escape(md_text)}</pre>"


def _html_to_plain_text(html_text: str) -> str:
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html_text, "lxml")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        return soup.get_text("\n", strip=False).strip() + "\n"
    except Exception:
        return re.sub(r"<[^>]+>", "", html_text)


def _word_com_convert(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pythoncom  # type: ignore
    import win32com.client  # type: ignore

    abs_src = str(src.resolve())
    abs_dst = str(dst.resolve())
    dst.parent.mkdir(parents=True, exist_ok=True)

    with COM_LOCK:
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled before starting Word.")
        progress_cb(15.0, "Microsoft Word")
        pythoncom.CoInitialize()
        word = None
        doc = None
        try:
            word = win32com.client.DispatchEx("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            try:
                word.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
            except Exception:
                pass

            progress_cb(35.0, "Opening in Word")
            open_kwargs: dict[str, Any] = {
                "FileName": abs_src,
                "ConfirmConversions": False,
                "ReadOnly": True,
                "AddToRecentFiles": False,
                "Visible": False,
            }
            doc = word.Documents.Open(**open_kwargs)
            if cancel_event.is_set():
                raise ConversionCancelled("Cancelled during Word conversion.")

            progress_cb(70.0, f"Exporting {dst_ext.upper()}")
            if dst_ext == "pdf":
                doc.ExportAsFixedFormat(
                    OutputFileName=abs_dst,
                    ExportFormat=17,  # wdExportFormatPDF
                    OpenAfterExport=False,
                    OptimizeFor=0,  # wdExportOptimizeForPrint
                    Range=0,
                    Item=0,
                    IncludeDocProps=True,
                    KeepIRM=True,
                    CreateBookmarks=1,
                    DocStructureTags=True,
                    BitmapMissingFonts=True,
                    UseISO19005_1=False,
                )
            else:
                fmt_code = _WORD_FORMAT_CODES[dst_ext]
                doc.SaveAs2(FileName=abs_dst, FileFormat=fmt_code, AddToRecentFiles=False)

            progress_cb(95.0, "Finishing Word")
            if not dst.exists() or dst.stat().st_size == 0:
                raise RuntimeError("Word finished without writing a non-empty output file.")
            return dst
        finally:
            if doc is not None:
                try:
                    doc.Close(SaveChanges=0)
                except Exception:
                    pass
                doc = None
            if word is not None:
                try:
                    word.Quit(SaveChanges=0)
                except Exception:
                    pass
                word = None
            import gc
            gc.collect()
            pythoncom.CoUninitialize()


def _excel_com_to_pdf(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pythoncom  # type: ignore
    import win32com.client  # type: ignore

    abs_src = str(src.resolve())
    abs_dst = str(dst.resolve())
    dst.parent.mkdir(parents=True, exist_ok=True)

    with COM_LOCK:
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled before starting Excel.")
        progress_cb(15.0, "Microsoft Excel")
        pythoncom.CoInitialize()
        excel = None
        wb = None
        try:
            excel = win32com.client.DispatchEx("Excel.Application")
            excel.Visible = False
            excel.DisplayAlerts = False
            excel.ScreenUpdating = False
            progress_cb(35.0, "Opening workbook")
            wb = excel.Workbooks.Open(abs_src, UpdateLinks=0, ReadOnly=True)
            for ws in wb.Worksheets:
                try:
                    ws.PageSetup.Zoom = False
                    ws.PageSetup.FitToPagesWide = 1
                    ws.PageSetup.FitToPagesTall = False
                except Exception:
                    pass
            if cancel_event.is_set():
                raise ConversionCancelled("Cancelled during Excel export.")
            progress_cb(72.0, "Exporting PDF")
            wb.ExportAsFixedFormat(0, abs_dst)
            if not dst.exists() or dst.stat().st_size == 0:
                raise RuntimeError("Excel finished without writing a non-empty PDF.")
            return dst
        finally:
            if wb is not None:
                try:
                    wb.Close(SaveChanges=False)
                except Exception:
                    pass
                wb = None
            if excel is not None:
                try:
                    excel.Quit()
                except Exception:
                    pass
                excel = None
            import gc
            gc.collect()
            pythoncom.CoUninitialize()


def _ppt_com_to_pdf(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pythoncom  # type: ignore
    import win32com.client  # type: ignore

    abs_src = str(src.resolve())
    abs_dst = str(dst.resolve())
    dst.parent.mkdir(parents=True, exist_ok=True)

    with COM_LOCK:
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled before starting PowerPoint.")
        progress_cb(15.0, "Microsoft PowerPoint")
        pythoncom.CoInitialize()
        ppt = None
        pres = None
        try:
            ppt = win32com.client.DispatchEx("PowerPoint.Application")
            progress_cb(40.0, "Opening presentation")
            pres = ppt.Presentations.Open(abs_src, ReadOnly=True, Untitled=False, WithWindow=False)
            if cancel_event.is_set():
                raise ConversionCancelled("Cancelled during PowerPoint export.")
            progress_cb(75.0, "Exporting PDF")
            pres.SaveAs(abs_dst, 32)  # ppSaveAsPDF
            if not dst.exists() or dst.stat().st_size == 0:
                raise RuntimeError("PowerPoint finished without writing a non-empty PDF.")
            return dst
        finally:
            if pres is not None:
                try:
                    pres.Close()
                except Exception:
                    pass
                pres = None
            if ppt is not None:
                try:
                    ppt.Quit()
                except Exception:
                    pass
                ppt = None
            import gc
            gc.collect()
            pythoncom.CoUninitialize()


def _libreoffice_convert(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    eng = detect_engines()
    soffice = eng["soffice_path"]
    if not soffice:
        raise RuntimeError("LibreOffice not found.")

    progress_cb(20.0, "LibreOffice")
    with tempfile.TemporaryDirectory(prefix="omni_lo_") as td:
        cmd = [soffice, "--headless", "--convert-to", dst_ext, "--outdir", td, str(src.resolve())]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180, **subprocess_kwargs())
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled.")
        produced = Path(td) / f"{src.stem}.{dst_ext}"
        if not produced.exists():
            matches = list(Path(td).glob(f"*.{dst_ext}"))
            if matches:
                produced = matches[0]
            else:
                raise RuntimeError(f"LibreOffice failed ({res.returncode}): {res.stderr or res.stdout}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), str(dst))
    progress_cb(95.0, "Finishing LibreOffice")
    return dst


def _browser_html_to_pdf(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    eng = detect_engines()
    browser = eng["browser_path"]
    if not browser:
        raise RuntimeError("No Chromium browser found for HTML to PDF rendering.")

    progress_cb(15.0, f"Preparing {src_ext.upper()}")
    temp_html: Path | None = None
    try:
        if src_ext == "md":
            md_text = _read_text_auto(src)
            full_html = _wrap_html_doc(_md_to_html_body(md_text), title=src.stem)
            fd, tmp_name = tempfile.mkstemp(suffix=".html", prefix="omni_md_")
            os.close(fd)
            temp_html = Path(tmp_name)
            temp_html.write_text(full_html, encoding="utf-8")
            render_target = temp_html
        elif src_ext == "txt":
            txt = _read_text_auto(src)
            full_html = _wrap_html_doc(f"<pre>{html_lib.escape(txt)}</pre>", title=src.stem)
            fd, tmp_name = tempfile.mkstemp(suffix=".html", prefix="omni_txt_")
            os.close(fd)
            temp_html = Path(tmp_name)
            temp_html.write_text(full_html, encoding="utf-8")
            render_target = temp_html
        else:
            render_target = src.resolve()

        uri = render_target.as_uri()
        dst.parent.mkdir(parents=True, exist_ok=True)
        abs_dst = str(dst.resolve())

        progress_cb(45.0, eng["browser_name"] or "Headless Browser")
        with tempfile.TemporaryDirectory(prefix="omni_br_") as user_dir:
            cmd = [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-extensions",
                "--no-first-run",
                "--no-pdf-header-footer",
                f"--user-data-dir={user_dir}",
                f"--print-to-pdf={abs_dst}",
                uri,
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **subprocess_kwargs())
            start = time.monotonic()
            while proc.poll() is None:
                if cancel_event.is_set():
                    proc.terminate()
                    raise ConversionCancelled("Cancelled.")
                if time.monotonic() - start > 120:
                    proc.terminate()
                    raise TimeoutError("Browser PDF rendering timed out.")
                time.sleep(0.15)
            _, err = proc.communicate(timeout=5)
            if not dst.exists() or dst.stat().st_size == 0:
                raise RuntimeError(f"Browser PDF render failed: {err.decode('utf-8', errors='replace')[:400]}")
        progress_cb(95.0, "Finishing PDF")
        return dst
    finally:
        if temp_html and temp_html.exists():
            try:
                temp_html.unlink()
            except Exception:
                pass


def _pdf_to_docx_smart(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    eng = detect_engines()
    if eng["word_exe"]:
        try:
            return _word_com_convert(src, dst, src_ext, dst_ext, options, progress_cb, cancel_event)
        except ConversionCancelled:
            raise
        except Exception:
            progress_cb(40.0, "Fallback: PyMuPDF")
    return _pdf_to_docx_fitz(src, dst, src_ext, dst_ext, options, progress_cb, cancel_event)


def _pdf_to_docx_fitz(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pymupdf as fitz  # type: ignore
    from docx import Document  # type: ignore
    from docx.shared import Inches  # type: ignore

    doc = Document()
    pdf = fitz.open(str(src))
    try:
        total = max(len(pdf), 1)
        for i, page in enumerate(pdf):
            if cancel_event.is_set():
                raise ConversionCancelled("Cancelled.")
            progress_cb(10.0 + (i / total) * 80.0, f"Extracting page {i + 1}/{total}")
            if i > 0:
                doc.add_page_break()
            blocks = page.get_text("dict").get("blocks", [])
            for b in blocks:
                if b.get("type") == 0:  # text
                    lines = []
                    for line in b.get("lines", []):
                        spans_text = "".join(s.get("text", "") for s in line.get("spans", []))
                        if spans_text.strip():
                            lines.append(spans_text)
                    if lines:
                        doc.add_paragraph("\n".join(lines))
                elif b.get("type") == 1 and b.get("image"):  # image
                    try:
                        img_bytes = b["image"]
                        ext = b.get("ext", "png")
                        fd, tmp_img = tempfile.mkstemp(suffix=f".{ext}", prefix="omni_pimg_")
                        os.close(fd)
                        tmp_p = Path(tmp_img)
                        tmp_p.write_bytes(img_bytes)
                        try:
                            bbox = b.get("bbox", [0, 0, 200, 100])
                            width_in = max(1.0, min(6.5, (bbox[2] - bbox[0]) / 72.0))
                            doc.add_picture(str(tmp_p), width=Inches(width_in))
                        finally:
                            tmp_p.unlink(missing_ok=True)
                    except Exception:
                        pass
        dst.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(dst))
        return dst
    finally:
        pdf.close()


def _pdf_to_text_formats(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    import pymupdf as fitz  # type: ignore

    pdf = fitz.open(str(src))
    try:
        total = max(len(pdf), 1)
        chunks: list[str] = []
        for i, page in enumerate(pdf):
            if cancel_event.is_set():
                raise ConversionCancelled("Cancelled.")
            progress_cb(10.0 + (i / total) * 80.0, f"Reading page {i + 1}/{total}")
            if dst_ext == "html":
                chunks.append(f"<section class='pdf-page'>{page.get_text('html')}</section>")
            elif dst_ext == "md":
                chunks.append(f"## Page {i + 1}\n\n{page.get_text('text').strip()}")
            else:
                chunks.append(page.get_text("text"))

        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst_ext == "html":
            dst.write_text(_wrap_html_doc("\n<hr>\n".join(chunks), title=src.stem), encoding="utf-8")
        elif dst_ext == "md":
            dst.write_text("\n\n---\n\n".join(chunks) + "\n", encoding="utf-8")
        else:
            dst.write_text("\n\n".join(chunks), encoding="utf-8")
        return dst
    finally:
        pdf.close()


def _text_like_to_pdf_reportlab(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    from reportlab.lib.pagesizes import A4, letter  # type: ignore
    from reportlab.lib.styles import getSampleStyleSheet  # type: ignore
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer  # type: ignore

    page_size = letter if options.get("page_size") == "letter" else A4
    styles = getSampleStyleSheet()
    story: list[Any] = []

    progress_cb(25.0, "Building PDF")
    paragraphs: list[str] = []
    if src_ext == "docx":
        from docx import Document  # type: ignore

        d = Document(str(src))
        paragraphs = [p.text for p in d.paragraphs if p.text.strip()]
    elif src_ext == "pptx":
        from pptx import Presentation  # type: ignore

        prs = Presentation(str(src))
        for idx, slide in enumerate(prs.slides, 1):
            paragraphs.append(f"Slide {idx}")
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    paragraphs.append(shape.text_frame.text.strip())
    elif src_ext == "html":
        paragraphs = _html_to_plain_text(_read_text_auto(src)).splitlines()
    else:
        paragraphs = _read_text_auto(src).splitlines()

    for line in paragraphs:
        if cancel_event.is_set():
            raise ConversionCancelled("Cancelled.")
        text = line.strip()
        if not text:
            story.append(Spacer(1, 6))
        else:
            story.append(Paragraph(html_lib.escape(text), styles["Normal"]))
            story.append(Spacer(1, 4))

    if not story:
        story.append(Paragraph("(Empty document)", styles["Normal"]))

    dst.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(dst), pagesize=page_size)
    doc.build(story)
    progress_cb(95.0, "Finishing PDF")
    return dst


def _markup_convert(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    progress_cb(30.0, f"Converting {src_ext.upper()} to {dst_ext.upper()}")
    dst.parent.mkdir(parents=True, exist_ok=True)

    # Read source into plain text or html
    if src_ext == "docx":
        from docx import Document  # type: ignore

        d = Document(str(src))
        lines = [p.text for p in d.paragraphs]
        raw_text = "\n\n".join(lines)
        if dst_ext == "html":
            body = "".join(f"<p>{html_lib.escape(p)}</p>" for p in lines if p.strip())
            dst.write_text(_wrap_html_doc(body, title=src.stem), encoding="utf-8")
            return dst
        if dst_ext == "md":
            dst.write_text(raw_text + "\n", encoding="utf-8")
            return dst
        dst.write_text(raw_text + "\n", encoding="utf-8")
        return dst

    if src_ext == "pptx":
        from pptx import Presentation  # type: ignore

        prs = Presentation(str(src))
        parts: list[str] = []
        for idx, slide in enumerate(prs.slides, 1):
            slide_texts = []
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    slide_texts.append(shape.text_frame.text.strip())
            heading = f"## Slide {idx}" if dst_ext == "md" else (f"<h2>Slide {idx}</h2>" if dst_ext == "html" else f"--- Slide {idx} ---")
            if dst_ext == "html":
                parts.append(heading + "".join(f"<p>{html_lib.escape(t)}</p>" for t in slide_texts))
            else:
                parts.append(heading + "\n" + "\n\n".join(slide_texts))
        joined = "\n\n".join(parts)
        if dst_ext == "html":
            dst.write_text(_wrap_html_doc(joined, title=src.stem), encoding="utf-8")
        else:
            dst.write_text(joined + "\n", encoding="utf-8")
        return dst

    text = _read_text_auto(src)

    if dst_ext == "docx":
        from docx import Document  # type: ignore

        d = Document()
        plain = _html_to_plain_text(text) if src_ext == "html" else text
        for line in plain.splitlines():
            if src_ext == "md" and line.startswith("# "):
                d.add_heading(line[2:].strip(), level=1)
            elif src_ext == "md" and line.startswith("## "):
                d.add_heading(line[3:].strip(), level=2)
            elif src_ext == "md" and line.startswith("### "):
                d.add_heading(line[4:].strip(), level=3)
            elif line.strip():
                d.add_paragraph(line)
        d.save(str(dst))
        return dst

    if src_ext == "md" and dst_ext == "html":
        dst.write_text(_wrap_html_doc(_md_to_html_body(text), title=src.stem), encoding="utf-8")
        return dst

    if src_ext == "txt" and dst_ext == "html":
        dst.write_text(_wrap_html_doc(f"<pre>{html_lib.escape(text)}</pre>", title=src.stem), encoding="utf-8")
        return dst

    if src_ext == "html" and dst_ext in ("txt", "md"):
        dst.write_text(_html_to_plain_text(text), encoding="utf-8")
        return dst

    # txt <-> md
    dst.write_text(text, encoding="utf-8")
    return dst


def _word_com_safe_pdf(
    src: Path,
    dst: Path,
    src_ext: str,
    dst_ext: str,
    options: dict[str, Any],
    progress_cb: ProgressCallback,
    cancel_event: threading.Event,
) -> Path:
    try:
        return _word_com_convert(src, dst, src_ext, dst_ext, options, progress_cb, cancel_event)
    except ConversionCancelled:
        raise
    except Exception:
        if src_ext in ("docx", "txt", "html", "md"):
            return _text_like_to_pdf_reportlab(src, dst, src_ext, dst_ext, options, progress_cb, cancel_event)
        raise


def register_document_converters(graph: ConversionGraph) -> None:
    eng = detect_engines()

    # Priority 1: Microsoft Word COM for high-fidelity Office docs
    if eng["word_exe"]:
        graph.register(
            ["doc", "docx", "rtf", "odt"],
            ["pdf"],
            _word_com_safe_pdf,
            engine="Word COM",
            weight=1,
            category="documents",
        )
        graph.register(
            ["doc", "docx", "rtf", "odt"],
            ["docx", "doc", "rtf", "odt", "html", "txt"],
            _word_com_convert,
            engine="Word COM",
            weight=2,
            category="documents",
        )
    elif eng["soffice_path"]:
        graph.register(
            ["doc", "docx", "rtf", "odt"],
            ["pdf", "docx", "doc", "rtf", "odt", "html", "txt"],
            _libreoffice_convert,
            engine="LibreOffice",
            weight=2,
            category="documents",
        )

    # Excel COM -> PDF
    if eng["excel_exe"]:
        graph.register(
            ["xls", "xlsx", "ods", "csv"],
            ["pdf"],
            _excel_com_to_pdf,
            engine="Excel COM",
            weight=1,
            category="documents",
        )
    elif eng["soffice_path"]:
        graph.register(
            ["xls", "xlsx", "ods"],
            ["pdf"],
            _libreoffice_convert,
            engine="LibreOffice",
            weight=2,
            category="documents",
        )

    # PowerPoint COM -> PDF
    if eng["ppt_exe"]:
        graph.register(
            ["ppt", "pptx", "odp"],
            ["pdf"],
            _ppt_com_to_pdf,
            engine="PowerPoint COM",
            weight=1,
            category="documents",
        )
    elif eng["soffice_path"]:
        graph.register(
            ["ppt", "pptx", "odp"],
            ["pdf"],
            _libreoffice_convert,
            engine="LibreOffice",
            weight=2,
            category="documents",
        )

    # Headless Edge / Chrome for HTML, MD, TXT -> PDF
    if eng["browser_path"]:
        graph.register(
            ["html", "md", "txt"],
            ["pdf"],
            _browser_html_to_pdf,
            engine=eng["browser_name"] or "Headless Browser",
            weight=2,
            category="documents",
        )

    # Pure-Python PDF fallbacks and text extractions
    if eng["pymupdf"]:
        graph.register(
            ["pdf"],
            ["txt", "md", "html"],
            _pdf_to_text_formats,
            engine="PyMuPDF",
            weight=1,
            category="documents",
        )
        if eng["python_docx"]:
            graph.register(
                ["pdf"],
                ["docx"],
                _pdf_to_docx_fitz,
                engine="PyMuPDF → python-docx",
                weight=1,
                category="documents",
            )

    if eng["reportlab"]:
        graph.register(
            ["txt", "md", "html", "docx", "pptx"],
            ["pdf"],
            _text_like_to_pdf_reportlab,
            engine="ReportLab",
            weight=6,
            category="documents",
        )

    # Markup / text conversions
    graph.register(
        ["md", "html", "txt", "docx", "pptx"],
        ["md", "html", "txt", "docx"],
        _markup_convert,
        engine="Python Document Engine",
        weight=4,
        category="documents",
    )
