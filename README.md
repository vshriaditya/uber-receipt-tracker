# Uber Receipt Tracker

Uber Receipt Tracker is a local-first macOS menu bar app for people who file Uber rides for reimbursement in batches.

If you take a lot of work rides, Gmail quickly turns into a messy stack of Uber emails: interim charge summaries, final receipts, payment updates, refunds, duplicate-looking messages, and PDF links buried inside HTML. This app turns those emails into a clean local checklist so you can see exactly which receipts are still pending and which ones you have already filed.

## What It Solves

- Finds final Uber ride receipt emails in Gmail.
- Ignores interim charge summaries and payment adjustment emails.
- Extracts date, time, amount, driver, trip distance, pickup location, Trip ID, and the original Uber PDF receipt link.
- Shows a local browser tracker with filed vs. pending status.
- Saves progress locally in `tracker.json`.
- Lets you export a CSV for expense reports.
- Runs entirely on your Mac with no cloud backend and no database.

## Screens

The app has two parts:

- A macOS menu bar app for opening the tracker and triggering Gmail sync.
- A local web UI at `http://127.0.0.1:8765/` for filtering, filing, downloading original Uber PDFs, exporting CSV, and clearing/re-syncing history.

## Privacy Model

Everything is local:

- Gmail OAuth credentials stay on your machine.
- `token.json` stays on your machine.
- Receipt state is stored in `tracker.json`.
- Downloaded PDFs are stored in `pdfs/`.
- No backend service is used.

The repository intentionally does **not** include `credentials.json`, `token.json`, `tracker.json`, or downloaded PDFs.

## Requirements

- macOS
- Python 3.9+
- A Gmail account that receives Uber receipts
- A Google Cloud OAuth Desktop Client with Gmail API enabled

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install rumps google-auth-oauthlib google-api-python-client beautifulsoup4 requests
```

## Google OAuth Setup

1. Go to [Google Cloud Console](https://console.cloud.google.com/).
2. Create or select a project.
3. Enable the Gmail API.
4. Create an OAuth consent screen.
5. Create an OAuth Client ID with application type **Desktop app**.
6. Download the OAuth JSON file.
7. Rename it to `credentials.json`.
8. Put it next to `app.py`.

On first run, the app opens a browser for Google login and creates `token.json`.

## Run

```bash
.venv/bin/python app.py
```

Then open the tracker from the menu bar icon, or visit:

```text
http://127.0.0.1:8765/
```

## Usage

1. Click **Sync Gmail** and choose a start date.
2. Review the parsed Uber receipts.
3. Download original Uber receipt PDFs from rows that include a PDF link.
4. Mark receipts as filed as you submit expenses.
5. Export CSV when needed.
6. Use **Clear history** to reset local state and re-sync from scratch.

## Files

```text
UberReceiptTracker/
├── app.py                # menu bar app, Gmail sync, parser, local server
├── tracker.html          # single-file browser UI
├── tracker.example.json  # empty example data store
├── credentials.json      # local only, ignored by git
├── token.json            # local only, ignored by git
├── tracker.json          # local only, ignored by git
├── pdfs/                 # local downloaded PDFs, ignored by git except .gitkeep
└── SETUP.md              # detailed setup guide
```

## Packaging

The simplest way to move this app between Macs is to copy the folder, recreate `.venv`, and add your own `credentials.json`.

A macOS `.app` bundle can be built with PyInstaller, but unsigned local OAuth apps can run into extra macOS security prompts. Folder-based usage is usually easier for personal/internal tools.

## Disclaimer

This is an independent local utility and is not affiliated with Uber or Google.
