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


def _free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_phone_access(running, monkeypatch):
    base, tok, opened = running
    monkeypatch.setattr(server, "PHONE_PORT", _free_port())
    monkeypatch.setattr(server, "lan_address", lambda: "127.0.0.1")
    assert call(base, tok, "phone") == {"enabled": False}
    info = call(base, tok, "phone", {"enabled": True})
    assert info["enabled"] and "<svg" in info["qr_svg"]
    phone_base, key = info["url"].split("/#token=")

    try:
        # phone can work on matters and see approvals
        mid = call(phone_base, key, "matters", {"name": "From phone", "client": "C"})["id"]
        assert call(phone_base, key, "settings")["remote"] is True
        assert call(phone_base, key, "approvals") == []
        matters.save_document(mid, "memo.md", "# Memo")
        req = urllib.request.Request(f"{phone_base}/api/matters/{mid}/documents/memo.docx", headers={"X-Token": key})
        with urllib.request.urlopen(req) as r:
            assert r.headers["Content-Type"].startswith("application/vnd.openxmlformats")
            assert r.read()[:2] == b"PK"  # .docx is a zip
        # ...but cannot change settings, phone access, or open files on the computer
        for path, body in [("settings", {"api_key": "x"}), ("phone", {"enabled": False}),
                           (f"matters/{mid}/open", {"filename": "memo.docx"}), ("open-data-folder", {})]:
            with pytest.raises(urllib.error.HTTPError) as e:
                call(phone_base, key, path, body)
            assert e.value.code == 403, path
        # the page and icons load for the home-screen app
        assert b"manifest" in urllib.request.urlopen(phone_base + "/").read()
        assert urllib.request.urlopen(phone_base + "/icon-192.png").read()[:4] == b"\x89PNG"

        # reset: old phone key stops working
        call(base, tok, "phone", {"reset": True})
        with pytest.raises(urllib.error.HTTPError) as e:
            call(phone_base, key, "matters")
        assert e.value.code == 403
    finally:
        call(base, tok, "phone", {"enabled": False})


def test_approval_visible_to_any_device(running):
    base, tok, _ = running
    mid = call(base, tok, "matters", {"name": "A", "client": "B"})["id"]
    job = call(base, tok, f"matters/{mid}/ask", {"instruction": "go"})["job"]
    for _ in range(50):
        pending = call(base, tok, "approvals")
        if pending:
            break
        time.sleep(0.05)
    assert pending[0]["job"] == job and pending[0]["matter"] == mid
    assert call(base, tok, f"matters/{mid}")["job"] == job
    call(base, tok, f"jobs/{job}/decide", {"approved": False})
    for _ in range(50):
        if call(base, tok, f"jobs/{job}")["done"]:
            break
        time.sleep(0.05)
    assert call(base, tok, "approvals") == []
