"""Matter files on local disk: documents, deadlines, activity log, conflicts check.

Nothing here calls the model - this is the firm's file room and docket.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import date, datetime
from difflib import SequenceMatcher
from pathlib import Path

from . import config, documents


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "matter"


def matter_dir(matter_id: str) -> Path:
    # Reject path tricks: matter ids are generated slugs only.
    if not re.fullmatch(r"[a-z0-9-]+", matter_id):
        raise ValueError(f"Invalid matter id: {matter_id!r}")
    path = config.MATTERS_DIR / matter_id
    if not path.is_dir():
        raise FileNotFoundError(f"No such matter: {matter_id}")
    return path


def _read_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2))


# ---------- matters ----------

def create_matter(name: str, client: str, description: str = "") -> str:
    config.MATTERS_DIR.mkdir(parents=True, exist_ok=True)
    base = f"{date.today():%Y%m%d}-{_slug(name)}"
    matter_id, n = base, 2
    while (config.MATTERS_DIR / matter_id).exists():
        matter_id, n = f"{base}-{n}", n + 1
    path = config.MATTERS_DIR / matter_id
    (path / "documents").mkdir(parents=True)
    _write_json(path / "matter.json", {
        "id": matter_id, "name": name, "client": client,
        "description": description, "opened": datetime.now().isoformat(timespec="seconds"),
        "status": "open",
    })
    _write_json(path / "deadlines.json", [])
    log(matter_id, f"Matter opened for client {client}.")
    return matter_id


def list_matters() -> list[dict]:
    if not config.MATTERS_DIR.exists():
        return []
    return [
        _read_json(p / "matter.json", {})
        for p in sorted(config.MATTERS_DIR.iterdir())
        if (p / "matter.json").exists()
    ]


def matter_info(matter_id: str) -> dict:
    return _read_json(matter_dir(matter_id) / "matter.json", {})


def log(matter_id: str, entry: str) -> None:
    path = matter_dir(matter_id) / "activity.log"
    with path.open("a") as f:
        f.write(f"{datetime.now().isoformat(timespec='seconds')}  {entry}\n")


def read_log(matter_id: str, last: int = 30) -> str:
    path = matter_dir(matter_id) / "activity.log"
    return "\n".join(path.read_text().splitlines()[-last:]) if path.exists() else ""


# ---------- documents ----------

def _doc_path(matter_id: str, filename: str) -> Path:
    name = Path(filename).name  # strip any directory components
    if not name or name.startswith("."):
        raise ValueError(f"Invalid filename: {filename!r}")
    return matter_dir(matter_id) / "documents" / name


def save_document(matter_id: str, filename: str, content: str) -> list[str]:
    """Save a draft as Markdown (for the agents) and as a Word .docx (for you). Returns both names."""
    path = _doc_path(matter_id, filename)
    if path.suffix.lower() not in (".md", ".txt"):
        path = path.with_name(path.stem + ".md")
    body = content if content.startswith("DRAFT") else config.DRAFT_BANNER + "\n" + content
    path.write_text(body)
    word = documents.markdown_to_docx(body, path.with_suffix(".docx"), banner=config.DRAFT_BANNER)
    log(matter_id, f"Saved document {path.name} and {word.name}")
    return [path.name, word.name]


def _extracted_path(path: Path) -> Path:
    return path.with_name(path.name + ".txt")  # e.g. lease.pdf -> lease.pdf.txt


def attach_file(matter_id: str, src: Path, client=None, model: str | None = None) -> list[str]:
    """Copy a .docx/.pdf/text file into the matter and save its text next to it.

    Scanned PDFs (no text layer) are transcribed by Claude if a client is given.
    Returns the filenames added; the agents read the extracted text.
    """
    suffix = src.suffix.lower()
    if suffix not in documents.SUPPORTED:
        documents.extract_text(src)  # raises a helpful ValueError
    dest = _doc_path(matter_id, src.name)
    n = 2
    while dest.exists():  # phones name every photo "image.jpg" - never overwrite
        dest = dest.with_name(f"{Path(src.name).stem}-{n}{dest.suffix}")
        n += 1
    shutil.copyfile(src, dest)
    added = [dest.name]
    if suffix in documents.IMAGE_TYPES:
        if client is None:
            text, note = "", " (photo - not transcribed: add your Claude API key in Settings)"
        else:
            try:
                text = documents.transcribe_image_with_claude(dest, client, model or config.MODEL)
                note = " (photo - transcribed by Claude; check against the original)"
            except Exception as e:
                text, note = "", f" (photo - transcription failed: {e})"
        _extracted_path(dest).write_text(f"[Text from photo {dest.name}{note}]\n\n{text}")
        added.append(_extracted_path(dest).name)
    elif suffix in (".docx", ".pdf"):
        text = documents.extract_text(dest)
        note = ""
        if suffix == ".pdf" and documents.looks_scanned(text, documents.pdf_page_count(dest)):
            if client is None:
                note = " (scanned PDF - little text found)"
            else:
                try:
                    text = documents.transcribe_pdf_with_claude(dest, client, model or config.MODEL)
                    note = " (scanned PDF - transcribed by Claude; check against the original)"
                except Exception as e:  # keep the attachment even if transcription fails
                    note = f" (scanned PDF - transcription failed: {e})"
        _extracted_path(dest).write_text(f"[Text extracted from {dest.name}{note}]\n\n{text}")
        added.append(_extracted_path(dest).name)
    log(matter_id, f"Attorney attached {dest.name}")
    return added


def read_document(matter_id: str, filename: str) -> str:
    path = _doc_path(matter_id, filename)
    if path.suffix.lower() in (".docx", ".pdf") or path.suffix.lower() in documents.IMAGE_TYPES:
        extracted = _extracted_path(path)
        if extracted.exists():
            return extracted.read_text()
        if path.suffix.lower() in documents.IMAGE_TYPES:
            return f"[{path.name} is a photo with no transcription available.]"
        return documents.extract_text(path)
    return path.read_text()


def list_documents(matter_id: str) -> list[str]:
    return sorted(p.name for p in (matter_dir(matter_id) / "documents").iterdir())


# ---------- deadlines / docket ----------

def add_deadline(matter_id: str, description: str, due_date: str, basis: str) -> dict:
    due = date.fromisoformat(due_date)  # raises on bad format
    path = matter_dir(matter_id) / "deadlines.json"
    items = _read_json(path, [])
    item = {"description": description, "due": due.isoformat(), "basis": basis,
            "status": "open", "verified_by_attorney": False}
    items.append(item)
    _write_json(path, items)
    log(matter_id, f"Deadline added: {due} - {description}")
    return item


def update_deadline(matter_id: str, index: int, status: str | None = None,
                    verified: bool | None = None) -> dict:
    """Mark a deadline done/open, or record that the attorney verified the date."""
    path = matter_dir(matter_id) / "deadlines.json"
    items = _read_json(path, [])
    if not 0 <= index < len(items):
        raise ValueError("No such deadline.")
    item = items[index]
    if status is not None:
        if status not in ("open", "done"):
            raise ValueError("Status must be open or done.")
        item["status"] = status
    if verified is not None:
        item["verified_by_attorney"] = bool(verified)
    _write_json(path, items)
    log(matter_id, f"Deadline updated: {item['due']} - {item['description']} "
                   f"[{item['status']}{', verified' if item['verified_by_attorney'] else ''}]")
    return item


def list_deadlines(matter_id: str) -> list[dict]:
    return _read_json(matter_dir(matter_id) / "deadlines.json", [])


def docket(days_ahead: int = 30) -> list[dict]:
    """Every open deadline across all matters, soonest first (overdue included)."""
    today = date.today()
    rows = []
    for m in list_matters():
        for index, d in enumerate(list_deadlines(m["id"])):
            if d.get("status") != "open":
                continue
            days = (date.fromisoformat(d["due"]) - today).days
            if days <= days_ahead:
                rows.append({**d, "matter": m["id"], "matter_name": m.get("name", m["id"]),
                             "index": index, "days_left": days})
    return sorted(rows, key=lambda r: r["due"])


# ---------- conflicts ----------

def _norm(name: str) -> str:
    name = name.lower()
    name = re.sub(r"\b(llc|inc|corp|corporation|co|ltd|lp|llp|pllc|company)\b\.?", "", name)
    return re.sub(r"[^a-z0-9 ]", "", name).strip()


def check_conflicts(names: list[str], threshold: float = 0.85) -> list[dict]:
    db = _read_json(config.CLIENTS_DB, {"parties": []}).get("parties", [])
    hits = []
    for query in names:
        q = _norm(query)
        for party in db:
            score = SequenceMatcher(None, q, _norm(party["name"])).ratio()
            if score >= threshold:
                hits.append({"searched": query, **party, "similarity": round(score, 2)})
    return hits
