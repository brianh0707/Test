"""Word and PDF: attaching, reading, scanned-PDF fallback, and .docx output."""
from types import SimpleNamespace as NS

import docx
import pytest
from pypdf import PdfWriter

from lawfirm import config, documents, matters


@pytest.fixture(autouse=True)
def tmp_firm(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MATTERS_DIR", tmp_path / "matters")


def _text_pdf(path, text):
    """Hand-built one-page PDF with a real text layer."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


def test_attach_word(tmp_path):
    src = tmp_path / "lease.docx"
    d = docx.Document()
    d.add_paragraph("Tenant shall pay rent monthly.")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Deposit", "$5,000"
    d.save(src)

    mid = matters.create_matter("Lease", "Jane")
    assert matters.attach_file(mid, src) == ["lease.docx", "lease.docx.txt"]
    text = matters.read_document(mid, "lease.docx")
    assert "Tenant shall pay rent monthly." in text and "Deposit | $5,000" in text


def test_attach_text_pdf(tmp_path):
    src = tmp_path / "notice.pdf"
    _text_pdf(src, "Notice of default under Section 12 of the lease agreement. " * 3)
    mid = matters.create_matter("Lease", "Jane")
    matters.attach_file(mid, src)
    assert "Notice of default" in matters.read_document(mid, "notice.pdf")


def test_scanned_pdf_uses_claude(tmp_path):
    src = tmp_path / "scan.pdf"
    w = PdfWriter()
    w.add_blank_page(612, 792)
    w.write(src)

    sent = {}

    def create(**kw):
        sent.update(kw)
        return NS(content=[NS(type="text", text="[Page 1]\nHandwritten demand letter")])

    mid = matters.create_matter("Lease", "Jane")
    matters.attach_file(mid, src, client=NS(messages=NS(create=create)))
    assert sent["messages"][0]["content"][0]["type"] == "document"
    text = matters.read_document(mid, "scan.pdf")
    assert "Handwritten demand letter" in text and "transcribed by Claude" in text


def test_unsupported_types(tmp_path):
    mid = matters.create_matter("Lease", "Jane")
    old = tmp_path / "old.doc"
    old.write_bytes(b"x")
    with pytest.raises(ValueError, match="Save As"):
        matters.attach_file(mid, old)


def test_markdown_to_docx(tmp_path):
    md = ("# Research Memo\n\n**Short answer:** Yes.\n\n- point one\n1. step one\n\n"
          "| Risk | Clause |\n|---|---|\n| High | 7.2 |\n")
    out = documents.markdown_to_docx(md, tmp_path / "m.docx", banner=config.DRAFT_BANNER)
    d = docx.Document(str(out))
    texts = [p.text for p in d.paragraphs]
    assert texts[0].startswith("DRAFT")
    assert "Research Memo" in texts and "Short answer: Yes." in texts
    assert d.tables[0].cell(1, 1).text == "7.2"
    assert any(p.style.name == "Heading 1" for p in d.paragraphs)


def test_phone_photo_transcribed_and_not_overwritten(tmp_path):
    from PIL import Image

    src = tmp_path / "image.jpg"
    Image.new("RGB", (4000, 3000), "white").save(src)
    sent = []

    def create(**kw):
        sent.append(kw)
        return NS(content=[NS(type="text", text="NOTICE TO VACATE")])

    client = NS(messages=NS(create=create))
    mid = matters.create_matter("Lease", "Jane")
    assert matters.attach_file(mid, src, client=client)[0] == "image.jpg"
    assert matters.attach_file(mid, src, client=client)[0] == "image-2.jpg"  # second photo kept
    block = sent[0]["messages"][0]["content"][0]
    assert block["type"] == "image" and block["source"]["media_type"] == "image/jpeg"
    assert "NOTICE TO VACATE" in matters.read_document(mid, "image-2.jpg")


def test_photo_without_key(tmp_path):
    from PIL import Image

    src = tmp_path / "p.png"
    Image.new("RGB", (10, 10)).save(src)
    mid = matters.create_matter("Lease", "Jane")
    matters.attach_file(mid, src)
    assert "Settings" in matters.read_document(mid, "p.png")
    heic = tmp_path / "x.heic"
    heic.write_bytes(b"x")
    with pytest.raises(ValueError, match="HEIC"):
        matters.attach_file(mid, heic)
