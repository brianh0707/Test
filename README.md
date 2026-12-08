# Agentic AI Law Firm

A team of AI agents built on Claude that works like a small law firm. **You are the supervising
attorney.** The AI prepares drafts. Nothing is saved to a matter file or put on the docket
until you approve it.

> ⚠️ Every output is a **DRAFT** for review by a licensed attorney. Check every citation and
> deadline yourself before you rely on it. Client matter files stay on your computer in `matters/`.
> That folder is in `.gitignore`, so it never gets committed. Matter text is sent to the Claude API
> to do the work.

## The firm

```
                 You (supervising attorney)
                            │  instruction / approvals
                            ▼
              Managing Partner (orchestrator)
     plans the work, delegates, saves documents, dockets deadlines
                            │  delegate (independent tasks run in parallel)
   ┌──────────┬──────────┬──┴───────┬───────────┬──────────┬──────────┐
 Intake   Conflicts   Research   Contracts  Litigation  Drafting   Review (QC)
 paralegal  clerk     associate  associate  associate   associate  last check before you
                     (web search)          (web search)
```

| Agent | What it does |
|---|---|
| **Managing Partner** | Reads your instruction and hands tasks to specialists. Runs intake and conflicts first on new matters. Sends drafts to QC. Asks you before saving or docketing. Ends with a **Next actions for the attorney** checklist. |
| Intake Paralegal | Turns notes into a structured intake memo: parties, timeline, goals, and questions for the client |
| Conflicts Clerk | Checks every party against `data/clients.json` and flags possible matches for you |
| Research Associate | Searches the web for primary sources, cites a URL for each, and writes a research memo |
| Contracts Associate | Lists contract risks (High/Medium/Low) with replacement language, or drafts contracts |
| Litigation Associate | Analyses claims and defenses, the evidence needed, deadlines with calculations, and strategy |
| Drafting Associate | Writes letters, demand letters, engagement letters, memos, and pleading outlines |
| Supervising Reviewer | Quality control: catches invented citations, bad deadlines, unsupported facts, and a missing jurisdiction |

## Desktop app (easiest)

Double-click **AI Law Firm**. A window opens with:

- **⏰ Deadlines** for the next 60 days, always on the left. Overdue items are red and anything due
  within 7 days is yellow. Click **✓ Done** when finished.
- **Matters**: click **+ New matter**, attach Word or PDF files with **📎**, type what you need (or
  click a quick button like *Review contract*), then **Send to the firm**.
- **✋ Approval pop-ups**: the firm asks before it saves a document or adds a deadline.
- **Documents**: click any document to open it in Word.
- **⚙️ Settings**: paste your Claude API key once. You get it at console.anthropic.com → API Keys.

Your files are kept in **Documents/AI Law Firm** on your computer.

### 📱 On your phone (iPhone or Android)

Your phone connects to the desktop app over the **same Wi-Fi**. Client files stay on your computer.

1. On the computer, click **📱 Phone** → **Turn on phone access**.
   - The first time, Windows or Mac asks whether to allow network connections. Choose **Allow**
     (on Windows, *Private networks*).
2. On the phone, open the **Camera** app, point it at the QR code, and tap the link.
3. Add it to your home screen. **iPhone:** Share ↑ → *Add to Home Screen*. **Android:** ⋮ →
   *Add to Home screen*. It then opens like an app.

On the phone you can check deadlines, mark them done, start work, **📷 photograph a letter or
document** (Claude types it up), **approve or decline** the firm's requests (including work started
on the computer), and open drafts in Word.

Keep the desktop app open while you use the phone. Only turn phone access on at a trusted office
or home network. Lost a phone? Click **Reset (lost phone)** to disconnect every phone.

### Getting the app

1. On GitHub, open this repository → **Actions** → the latest **Desktop app** run.
2. Download **AI-Law-Firm-Windows** (contains `AI Law Firm.exe`) or **AI-Law-Firm-Mac** (contains
   `AI Law Firm.zip`; unzip it and drag the app to Applications).
3. First launch: the app isn't code-signed yet, so your computer warns you.
   - **Windows:** "Windows protected your PC" → *More info* → *Run anyway*.
   - **Mac:** right-click the app → *Open* → *Open*.

Tagging a version (for example `v1.0`) also attaches both files to a GitHub Release.

To run the desktop app from source instead: `pip install -r requirements-desktop.txt`, then
`python -m lawfirm.desktop`. Add `--browser` to use your web browser instead of a window.

## Command line (optional)

### Setup (one time)

```bash
pip install -r requirements.txt
ant auth login        # or: export ANTHROPIC_API_KEY=sk-ant-...
```

### Daily use: the commands

```bash
# 1. Open a matter
python -m lawfirm new "Smith lease dispute" --client "Jane Smith" --notes "Commercial tenant, landlord withholding deposit"

# 2. Give the firm an instruction (attach Word, PDF, or text files with --file)
python -m lawfirm ask 20261208-smith-lease-dispute "Run intake and conflicts, then review the lease for our tenant" --file lease.pdf --file notes.docx

#    ...or add files to the matter any time
python -m lawfirm attach 20261208-smith-lease-dispute contract.docx scanned-letter.pdf

# 3. Or work back and forth
python -m lawfirm chat 20261208-smith-lease-dispute

# 4. See every upcoming and overdue deadline (run this every morning)
python -m lawfirm docket --days 30

# 5. See one matter: documents, deadlines, recent activity
python -m lawfirm status 20261208-smith-lease-dispute
```

The docket prints automatically at the end of every `ask` and `chat`, so deadlines stay in front of you.

## Word and PDF

- **In:** attach `.docx` (Word) and `.pdf` files, plus `.txt`/`.md`. The firm pulls out the text,
  including Word tables. A **scanned PDF** has no text layer, so Claude reads the page images
  and types up the text. Check that transcription against the original.
  Old `.doc` files: open them in Word and choose *Save As → .docx*.
- **Out:** every draft the firm saves is written twice: as `.md` and as a **Word `.docx`** with a
  red DRAFT banner. Open the `.docx` in Word to edit it. For a PDF, use *File → Save As → PDF* in Word.
- Files are in `matters/<matter-id>/documents/`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `LAWFIRM_MODEL` | `claude-opus-5-5` | Claude model used by all agents |
| `LAWFIRM_EFFORT` | per agent | Override thinking effort for every agent (`low`…`max`) |
| `LAWFIRM_MATTERS_DIR` | `./matters` | Where matter files are kept |
| `LAWFIRM_CLIENTS_DB` | `./data/clients.json` | Conflicts database. Replace the sample with your real list. |

## How it works (for developers)

- `lawfirm/agents.py`: the roster, each agent's instructions, and the tools each one may use.
- `lawfirm/engine.py`: the agent loop on the Claude Messages API. It uses adaptive thinking,
  prompt caching, and automatic refusal fallbacks. It runs delegations in parallel and puts an
  attorney approval check in front of `save_document` and `add_deadline`.
- `lawfirm/desktop.py`, `lawfirm/server.py`, `lawfirm/web/index.html`: the desktop app. It runs a
  local server on 127.0.0.1 that only answers requests carrying a per-launch secret, shown in a
  pywebview window. `app.py` is the PyInstaller entry point, and `.github/workflows/desktop.yml`
  builds the Windows and Mac apps.
- Phone: the same page is responsive and installable (manifest + icons). When turned on, a
  second listener on port 8765 (`LAWFIRM_PHONE_PORT`) accepts a separate persistent phone key,
  shown as a QR code. Phones cannot change settings or open files on the computer.
- `lawfirm/documents.py`: Word/PDF reading (python-docx, pypdf, Claude for scans) and `.docx` output.
- `lawfirm/matters.py`: the local file room, docket, activity log, and fuzzy conflicts search.
- `tests/`: offline tests with a fake Claude client (`python -m pytest`).

Current limits: Word output is basic formatting (headings, bullets, bold, tables), with no firm
letterhead yet. Each `chat` instruction starts a fresh conversation. Continuity comes from the matter
file (documents, deadlines, activity log).
