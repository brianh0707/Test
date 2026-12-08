"""Offline tests: the file room, docket, conflicts, and the agent loop with a fake Claude client."""
from datetime import date, timedelta
from types import SimpleNamespace as NS

import pytest

from lawfirm import config, matters
from lawfirm.agents import MANAGING_PARTNER, SPECIALISTS
from lawfirm.engine import Firm, tool_defs


@pytest.fixture(autouse=True)
def tmp_firm(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MATTERS_DIR", tmp_path / "matters")
    db = tmp_path / "clients.json"
    db.write_text('{"parties": [{"name": "Globex Corporation", "role": "adverse", "matter": "x"}]}')
    monkeypatch.setattr(config, "CLIENTS_DB", db)


def test_matter_documents_and_banner():
    mid = matters.create_matter("Lease dispute", "Jane Smith")
    assert matters.save_document(mid, "memo.md", "Hello") == ["memo.md", "memo.docx"]
    assert matters.list_documents(mid) == ["memo.docx", "memo.md"]
    assert matters.read_document(mid, "memo.md").startswith("DRAFT")
    with pytest.raises(ValueError):
        matters.matter_dir("../etc")
    # path components are stripped, so nothing escapes the matter folder
    matters.save_document(mid, "../../evil.md", "x")
    assert "evil.md" in matters.list_documents(mid)
    assert not (config.MATTERS_DIR.parent / "evil.md").exists()


def test_docket_sorted_and_overdue():
    mid = matters.create_matter("A", "B")
    matters.add_deadline(mid, "later", (date.today() + timedelta(days=10)).isoformat(), "rule")
    matters.add_deadline(mid, "overdue", (date.today() - timedelta(days=1)).isoformat(), "rule")
    matters.add_deadline(mid, "far", (date.today() + timedelta(days=90)).isoformat(), "rule")
    rows = matters.docket(30)
    assert [r["description"] for r in rows] == ["overdue", "later"]
    assert rows[0]["days_left"] == -1


def test_conflicts_fuzzy():
    assert matters.check_conflicts(["Globex Corp."])[0]["role"] == "adverse"
    assert matters.check_conflicts(["Initech"]) == []


def test_tool_defs_strict_and_scoped():
    names = {t["name"] for t in tool_defs(MANAGING_PARTNER)}
    assert "delegate" in names and "web_search" not in names
    research = tool_defs(SPECIALISTS["research"])
    assert any(t.get("type", "").startswith("web_search") for t in research)
    assert all(t["strict"] for t in tool_defs(MANAGING_PARTNER))


# ---------- fake Claude ----------

def _text(t):
    return NS(type="text", text=t)


def _use(i, name, inp):
    return NS(type="tool_use", id=i, name=name, input=inp)


def _resp(stop, *content):
    return NS(stop_reason=stop, content=list(content), stop_details=None)


class FakeClient:
    """Managing Partner delegates to research, saves a doc, dockets a deadline, then reports."""

    def __init__(self):
        self.calls = []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        system = kw["system"]
        if system.startswith("You are the Research Associate"):
            return _resp("end_turn", _text("Research memo: no authority found [UNVERIFIED - CHECK]."))
        turn = sum(1 for m in kw["messages"] if m["role"] == "assistant")
        if turn == 0:
            return _resp("tool_use", _use("t1", "delegate", {"specialist": "research", "task": "Research X"}))
        if turn == 1:
            return _resp("tool_use",
                         _use("t2", "save_document", {"filename": "memo.md", "content": "Memo body"}),
                         _use("t3", "add_deadline", {"description": "Answer due", "due_date": "2030-01-15",
                                                     "basis": "21 days from service"}))
        return _resp("end_turn", _text("Done. NEXT ACTIONS: verify answer deadline."))


def test_firm_loop_with_approvals():
    mid = matters.create_matter("Test", "Client")
    asked = []
    fake = FakeClient()
    firm = Firm(mid, approve=lambda q: asked.append(q) or "Answer due" not in q, report=lambda s: None, client=fake)
    out = firm.instruct("Handle it")

    assert "NEXT ACTIONS" in out
    assert matters.list_documents(mid) == ["memo.docx", "memo.md"]  # approved
    assert matters.list_deadlines(mid) == []                # declined by attorney
    assert len(asked) == 2
    # tool results returned in one user message, in order, with the decline reported
    last_user = fake.calls[-1]["messages"][-2]["content"]  # [-1] is the final assistant turn
    assert [r["tool_use_id"] for r in last_user] == ["t2", "t3"]
    assert "declined" in last_user[1]["content"]
    # every request uses the default model and fallbacks
    assert all(c["model"] == config.MODEL and c["fallbacks"] == "default" for c in fake.calls)


def test_tool_not_allowed_for_agent():
    mid = matters.create_matter("T", "C")
    firm = Firm(mid, approve=lambda q: True, report=lambda s: None, client=FakeClient())
    res = firm._execute(SPECIALISTS["intake"], _use("x", "save_document", {"filename": "a", "content": "b"}))
    assert res["is_error"]
