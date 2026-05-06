# Uber Receipt Tracker — Setup Guide

## What this does
- Sits in your macOS menu bar as 🧾
- Connects to Gmail and fetches ALL Uber receipt emails (read + unread)
- You pick the start date — it fetches everything from that date forward
- Parses each email: date, time, total amount, pickup, dropoff, driver name
- Downloads the receipt PDF from each email automatically
- Opens a local tracker in your browser — click receipts to mark as filed
- Filed/pending state is saved to disk and persists across sessions

---

## Step 1 — Install Python dependencies

Open Terminal and run one of these options.

Recommended for modern macOS/Homebrew Python:

```bash
python3 -m venv .venv
.venv/bin/pip install rumps google-auth-oauthlib google-api-python-client beautifulsoup4 requests
```

If your Python allows direct installs:

```bash
pip3 install rumps google-auth-oauthlib google-api-python-client beautifulsoup4 requests
```

---

## Step 2 — Google Cloud OAuth setup (~5 min, one-time)

1. Go to https://console.cloud.google.com
2. Click **"New Project"** → name it `Uber Receipt Tracker` → **Create**
3. Sidebar: **APIs & Services → Library** → search `Gmail API` → **Enable**
4. Sidebar: **APIs & Services → OAuth consent screen**
   - User type: **External** → Create
   - App name: `Uber Receipt Tracker`
   - User support email: your Gmail
   - Developer email: your Gmail
   - Save & Continue through all steps → **Back to Dashboard**
5. Under **Test users**: click **Add Users** → add the Gmail account that receives
   your Uber receipts → Save
6. Sidebar: **APIs & Services → Credentials**
   - **+ Create Credentials → OAuth client ID**
   - Application type: **Desktop app**
   - Name: `Uber Receipt Tracker` → **Create**
   - Click **Download JSON** on the created credential
7. Rename the downloaded file to `credentials.json`
8. Move it into this folder (next to `app.py`)

---

## Step 3 — First run

```bash
cd UberReceiptTracker
.venv/bin/python app.py
```

- A browser window opens for Google sign-in → sign in → click Allow
- The 🧾 icon appears in your menu bar
- `token.json` is created automatically (keeps you signed in)

---

## Step 4 — Sync receipts

1. Click **🧾** in the menu bar → **🔄 Sync Receipts…**
2. Enter the date to fetch FROM (e.g. `2026/01/01`) in format `YYYY/MM/DD`
3. Click **Sync** — the app fetches all emails, downloads PDFs, updates tracker
4. A macOS notification appears when done
5. Click **📂 Open Tracker** (or the notification) to open the browser tracker

---

## Step 5 — Daily use

| Action | How |
|---|---|
| See all receipts | 🧾 → Open Tracker |
| Fetch new receipts | 🧾 → Sync Receipts… (enter date, click Sync) |
| Mark a receipt filed | Click the receipt card in the tracker |
| Download the PDF | Hover the card → click ↓ icon |
| Export to CSV | Click the download icon in the top-right of tracker |
| Filter view | Use All / Pending / Filed tabs |

---

## Files in this folder

| File | Purpose |
|---|---|
| `app.py` | Menu bar app + Gmail sync + local server |
| `tracker.html` | Receipt tracker UI (opens in browser) |
| `tracker.json` | Your receipts data — auto-created on first sync |
| `credentials.json` | **You add this** — Google OAuth credentials |
| `token.json` | Auto-created after first login — keep it safe |
| `pdfs/` | Downloaded receipt PDFs — auto-populated |
| `SETUP.md` | This file |

---

## Launch at login (optional)

Add this to **System Settings → General → Login Items → Open at Login**:
Point it to a shell script containing:

```bash
#!/bin/bash
cd /path/to/UberReceiptTracker
.venv/bin/python app.py
```

Or use a launchd plist — ask me if you need that.

---

## Troubleshooting

**"Missing credentials.json"** — complete Step 2 and place the file next to `app.py`

**Sync finds 0 emails** — try an earlier date; also verify you authenticated
with the Gmail account that receives your Uber receipts

**PDF download says "not available"** — Uber's PDF links require login; the parsed
data (date/time/amount) will still show correctly. You can click the email link
manually in that case.

**Port already in use** — another process is on 8765; edit `PORT = 8765` in `app.py`
