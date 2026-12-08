"""Command line for the AI law firm.

  python -m lawfirm new "Smith lease dispute" --client "Jane Smith" --notes "..."
  python -m lawfirm matters
  python -m lawfirm ask <matter-id> "Review the attached lease for our tenant client" --file lease.pdf
  python -m lawfirm attach <matter-id> contract.docx scan.pdf
  python -m lawfirm chat <matter-id>
  python -m lawfirm docket [--days 30]
  python -m lawfirm status <matter-id>
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from . import config, matters


def _approver(auto: bool):
    def approve(question: str) -> bool:
        print(f"\n=== ATTORNEY APPROVAL NEEDED ===\n{question}")
        if auto:
            print("[auto-approved]")
            return True
        while True:
            answer = input("Approve? [y/n] ").strip().lower()
            if answer in ("y", "yes"):
                return True
            if answer in ("n", "no"):
                return False
    return approve


def _print_docket(days: int) -> None:
    rows = matters.docket(days)
    if not rows:
        print(f"No open deadlines in the next {days} days.")
        return
    print(f"DOCKET - open deadlines, next {days} days (overdue first)\n")
    for r in rows:
        flag = ("OVERDUE " if r["days_left"] < 0 else "TODAY   " if r["days_left"] == 0
                else "URGENT  " if r["days_left"] <= 7 else "        ")
        verified = "" if r.get("verified_by_attorney") else "  (verify)"
        print(f"{flag}{r['due']}  [{r['days_left']:>3}d]  {r['matter']}: {r['description']}{verified}")


def _attach(matter_id: str, files: list[str], client=None) -> list[str]:
    names = []
    for f in files:
        src = Path(f).expanduser()
        if not src.is_file():
            sys.exit(f"File not found: {src}")
        try:
            added = matters.attach_file(matter_id, src, client=client)
        except ValueError as e:
            sys.exit(str(e))
        print(f"Attached {src.name}" + (f" (text saved as {added[1]})" if len(added) > 1 else ""))
        names.append(src.name)
    return names


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="lawfirm", description="Agentic AI law firm (drafts for attorney review).")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("new", help="Open a new matter")
    s.add_argument("name")
    s.add_argument("--client", required=True)
    s.add_argument("--notes", default="", help="Short description of the matter")

    sub.add_parser("matters", help="List matters")

    s = sub.add_parser("ask", help="Give the Managing Partner one instruction")
    s.add_argument("matter_id")
    s.add_argument("instruction")
    s.add_argument("--file", action="append", default=[],
                   help="Attach a Word (.docx), PDF, or text file (repeatable)")
    s.add_argument("--yes", action="store_true", help="Auto-approve saves and deadlines (not recommended)")

    s = sub.add_parser("attach", help="Add Word/PDF/text files to a matter's file")
    s.add_argument("matter_id")
    s.add_argument("files", nargs="+")

    s = sub.add_parser("chat", help="Work on a matter interactively")
    s.add_argument("matter_id")
    s.add_argument("--yes", action="store_true")

    s = sub.add_parser("docket", help="Upcoming deadlines across all matters")
    s.add_argument("--days", type=int, default=30)

    s = sub.add_parser("status", help="Matter summary: documents, deadlines, recent activity")
    s.add_argument("matter_id")

    args = p.parse_args(argv)

    if args.cmd == "new":
        mid = matters.create_matter(args.name, args.client, args.notes)
        print(f"Opened matter: {mid}\nNext step: python -m lawfirm ask {mid} \"Run intake and conflicts\"")
    elif args.cmd == "matters":
        for m in matters.list_matters():
            print(f"{m['id']:45} {m['client']:25} {m['status']}")
    elif args.cmd == "attach":
        import anthropic  # used only if a PDF is a scan and needs Claude to read it

        try:
            client = anthropic.Anthropic()
        except anthropic.AnthropicError:
            client = None  # no credentials: scanned PDFs are attached without transcription
        _attach(args.matter_id, args.files, client=client)
    elif args.cmd == "docket":
        _print_docket(args.days)
    elif args.cmd == "status":
        mid = args.matter_id
        info = matters.matter_info(mid)
        print(f"{info['name']}  (client: {info['client']})\n")
        print("Documents:", ", ".join(matters.list_documents(mid)) or "none")
        print("\nDeadlines:")
        for d in matters.list_deadlines(mid):
            print(f"  {d['due']}  {d['description']}  [{d['status']}]")
        print(f"\nRecent activity:\n{matters.read_log(mid, 10)}")
    elif args.cmd in ("ask", "chat"):
        from .engine import Firm  # imported here so offline commands don't need the SDK

        firm = Firm(args.matter_id, approve=_approver(args.yes))
        if args.cmd == "ask":
            instruction = args.instruction
            if args.file:
                instruction += f"\n\nAttached to the matter file: {', '.join(_attach(args.matter_id, args.file, firm.client))}"
            print(f"Managing Partner is working on it ({config.MODEL})...\n")
            try:
                print("\n" + firm.instruct(instruction))
            except RuntimeError as e:
                sys.exit(str(e))
        else:
            print("Type an instruction for the Managing Partner. Empty line or 'quit' to exit.")
            while (line := input("\nattorney> ").strip()) not in ("", "quit", "exit"):
                print("\n" + firm.instruct(line))
        print("\nReminder: everything above is a DRAFT. Verify citations and deadlines before relying on them.")
        _print_docket(14)


if __name__ == "__main__":
    main()
