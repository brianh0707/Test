"""Desktop app server: token check, matters, uploads, jobs with approval round-trip."""
import json
import time
import urllib.error
import urllib.request

import docx
import pytest

from lawfirm import config, matters, server


class FakeFirm:
    def __init__(self, matter_id, approve, report):
        self.matter_id, self.approve, self.report = matter_id, approve, report

    def instruct(self, instruction):
        self.report("  -> Research Associate: looking into it")
        if self.approve("Save document 'memo.md'?"):
            matters.save_document(self.matter_id, "memo.md", "# Memo\n- point")
            return "Saved the memo. **Next:** verify citations."
        return "Attorney declined."


@pytest.fixture
def running(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODEL", config.MODEL)
    for name in ("API_KEY", "MATTERS_DIR", "CLIENTS_DB", "SETTINGS_FILE"):
        monkeypatch.setattr(config, name, getattr(config, name))
    config.API_KEY = None
    config.use_home(tmp_path / "home")
    opened = []
    app = server.App(firm_factory=FakeFirm, opener=opened.append)
    httpd, url = server.start(app)
    base = url.split("/#")[0]
    yield base, app.token, opened
    httpd.shutdown()


def call(base, token, path, body=None, headers=None, raw=None):
    h = {"X-Token": token, **(headers or {})}
    data = raw
    if body is not None:
        h["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    req = urllib.request.Request(f"{base}/api/{path}", data=data, headers=h, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def test_token_required(running):
    base, _, _ = running
    with pytest.raises(urllib.error.HTTPError) as e:
        call(base, "wrong", "matters")
    assert e.value.code == 403
    # the page itself loads without a token
    assert b"AI Law Firm" in urllib.request.urlopen(base + "/").read()


def test_full_flow(running, tmp_path):
    base, tok, opened = running
    mid = call(base, tok, "matters", {"name": "Smith lease", "client": "Jane Smith"})["id"]

    src = tmp_path / "lease.docx"
    d = docx.Document()
    d.add_paragraph("Rent is due on the first.")
    d.save(src)
    added = call(base, tok, f"matters/{mid}/attach", raw=src.read_bytes(), headers={"X-Filename": "lease.docx"})
    assert added["added"] == ["lease.docx", "lease.docx.txt"]

    job = call(base, tok, f"matters/{mid}/ask", {"instruction": "Review it"})["job"]
    for _ in range(50):
        state = call(base, tok, f"jobs/{job}")
        if state["pending"]:
            break
        time.sleep(0.05)
    assert "memo.md" in state["pending"]["text"]
    call(base, tok, f"jobs/{job}/decide", {"approved": True})
    for _ in range(50):
        state = call(base, tok, f"jobs/{job}")
        if state["done"]:
            break
        time.sleep(0.05)
    assert "Next" in state["result"] and state["events"]

    detail = call(base, tok, f"matters/{mid}")
    assert {"memo.md", "memo.docx", "lease.docx"} <= set(detail["documents"])

    call(base, tok, f"matters/{mid}/open", {"filename": "memo.docx"})
    assert opened[-1].name == "memo.docx"


def test_deadline_done_and_settings(running):
    base, tok, _ = running
    mid = call(base, tok, "matters", {"name": "A", "client": "B"})["id"]
    matters.add_deadline(mid, "Answer due", "2030-01-01", "21 days")
    call(base, tok, f"matters/{mid}/deadlines/0", {"verified": True})
    assert call(base, tok, f"matters/{mid}/deadlines/0", {"status": "done"})["status"] == "done"
    assert matters.list_deadlines(mid)[0]["verified_by_attorney"] is True

    assert call(base, tok, "settings")["has_key"] in (True, False)
    call(base, tok, "settings", {"api_key": "sk-ant-test", "model": ""})
    assert config.API_KEY == "sk-ant-test"
    assert json.loads(config.SETTINGS_FILE.read_text())["api_key"] == "sk-ant-test"


def test_bad_requests(running):
    base, tok, _ = running
    with pytest.raises(urllib.error.HTTPError) as e:
        call(base, tok, "matters", {"name": "", "client": ""})
    assert e.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as e:
        call(base, tok, "matters/..%2Fetc")
    assert e.value.code in (400, 404)
