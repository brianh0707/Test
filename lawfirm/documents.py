"""Word and PDF support: read text out of .docx/.pdf files, and write drafts as .docx."""
from __future__ import annotations

import base64
import re
from pathlib import Path

TEXT_TYPES = {".txt", ".md", ".text", ".csv", ".json"}
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
SUPPORTED = TEXT_TYPES | {".docx", ".pdf"} | set(IMAGE_TYPES)
MAX_PDF_BYTES = 30 * 1024 * 1024  # Claude API request limit is 32 MB


# ---------- reading ----------

def extract_text(path: Path) -> str:
    """Return the text of a .docx, .pdf, or text file. Raises ValueError for other types."""
    suffix = path.suffix.lower()
    if suffix in TEXT_TYPES:
        return path.read_text(errors="replace")
    if suffix == ".docx":
        return _docx_text(path)
    if suffix == ".pdf":
        return _pdf_text(path)
    if suffix in (".heic", ".heif"):
        raise ValueError(f"{path.name}: iPhone HEIC photo - choose the photo from the photo picker "
                         "(it converts to JPEG), or set Camera > Formats > Most Compatible.")
    if suffix == ".doc":
        raise ValueError(f"{path.name}: old .doc format - open it in Word and 'Save As' .docx.")
    raise ValueError(f"{path.name}: unsupported file type (use .docx, .pdf, .txt, or .md).")


def _docx_text(path: Path) -> str:
    import docx

    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs]
    for t, table in enumerate(d.tables, 1):
        parts.append(f"\n[Table {t}]")
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts).strip()


def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = [f"[Page {i}]\n{(page.extract_text() or '').strip()}" for i, page in enumerate(reader.pages, 1)]
    return "\n\n".join(pages).strip()


def looks_scanned(text: str, pages: int) -> bool:
    """A PDF with almost no extractable text is probably a scan (image only)."""
    body = re.sub(r"\[Page \d+\]", "", text)
    return len(body.strip()) < 100 * max(pages, 1)


def pdf_page_count(path: Path) -> int:
    from pypdf import PdfReader

    return len(PdfReader(str(path)).pages)


def transcribe_pdf_with_claude(path: Path, client, model: str) -> str:
    """For scanned PDFs: have Claude read the page images and transcribe them."""
    data = path.read_bytes()
    if len(data) > MAX_PDF_BYTES:
        raise ValueError(f"{path.name} is over 30 MB - split it into smaller PDFs.")
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                            "data": base64.standard_b64encode(data).decode()}},
            {"type": "text", "text": "Transcribe this document exactly, page by page. Start each page "
                                     "with [Page N]. Mark anything illegible as [illegible]. Output only "
                                     "the transcription."},
        ]}],
    )
    return "\n".join(b.text for b in response.content if b.type == "text").strip()


def _shrink_image(path: Path) -> tuple[bytes, str]:
    """Phone photos are large; the API takes images up to 5 MB. Resize to <=2000px JPEG."""
    from io import BytesIO

    from PIL import Image, ImageOps

    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((2000, 2000))
        out = BytesIO()
        img.save(out, "JPEG", quality=85)
    return out.getvalue(), "image/jpeg"


def transcribe_image_with_claude(path: Path, client, model: str) -> str:
    """Photo of a letter, notice, or contract page: have Claude transcribe it."""
    data, media_type = _shrink_image(path)
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                         "data": base64.standard_b64encode(data).decode()}},
            {"type": "text", "text": "This is a photo of a document. Transcribe its text exactly, keeping "
                                     "headings and paragraphs. Mark anything illegible as [illegible]. If it "
                                     "is not a document, describe what it shows in one paragraph. Output only "
                                     "the transcription."},
        ]}],
    )
    return "\n".join(b.text for b in response.content if b.type == "text").strip()


# ---------- writing ----------

_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*)")


def _add_runs(paragraph, text: str) -> None:
    for piece in _INLINE.split(text):
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            paragraph.add_run(piece[2:-2]).bold = True
        elif piece.startswith("*") and piece.endswith("*") and len(piece) > 2:
            paragraph.add_run(piece[1:-1]).italic = True
        elif piece:
            paragraph.add_run(piece)


def markdown_to_docx(markdown: str, dest: Path, banner: str = "") -> Path:
    """Write simple Markdown (headings, bullets, numbered lists, bold/italic, tables) to a Word file."""
    import docx
    from docx.shared import Pt, RGBColor

    d = docx.Document()
    d.styles["Normal"].font.name = "Times New Roman"
    d.styles["Normal"].font.size = Pt(12)

    if banner:
        for line in banner.strip().splitlines():
            run = d.add_paragraph().add_run(line)
            run.bold, run.font.size = True, Pt(9)
            run.font.color.rgb = RGBColor(0xB0, 0x00, 0x00)

    banner_lines = {b.strip() for b in banner.strip().splitlines()} if banner else set()
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if not stripped or stripped in banner_lines:
            pass  # blank line, or banner already written in red at the top
        elif stripped.startswith("|"):  # Markdown table
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            if rows:
                table = d.add_table(rows=len(rows), cols=max(len(r) for r in rows))
                table.style = "Table Grid"
                for r, row in enumerate(rows):
                    for c, cell in enumerate(row):
                        table.cell(r, c).text = cell.replace("**", "")
            continue
        elif m := re.match(r"^(#{1,4})\s+(.*)", stripped):
            d.add_heading(m.group(2).replace("**", ""), level=len(m.group(1)))
        elif m := re.match(r"^[-*•]\s+(.*)", stripped):
            _add_runs(d.add_paragraph(style="List Bullet"), m.group(1))
        elif m := re.match(r"^\d+[.)]\s+(.*)", stripped):
            _add_runs(d.add_paragraph(style="List Number"), m.group(1))
        elif re.fullmatch(r"-{3,}|\*{3,}", stripped):
            d.add_paragraph("_" * 40)
        else:
            _add_runs(d.add_paragraph(), stripped)
        i += 1

    d.save(str(dest))
    return dest
