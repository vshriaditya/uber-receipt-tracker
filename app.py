#!/usr/bin/env python3
"""
Uber Receipt Tracker - macOS menu bar app.

Install:
    pip3 install rumps google-auth-oauthlib google-api-python-client beautifulsoup4 requests

Run:
    python3 app.py
"""

from __future__ import annotations

import base64
import datetime
import email.utils
import html
import http.server
import json
import re
import socketserver
import threading
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any, Callable, Optional

import requests
import rumps
from bs4 import BeautifulSoup
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

BASE_DIR = Path(__file__).parent
CREDS_FILE = BASE_DIR / "credentials.json"
TOKEN_FILE = BASE_DIR / "token.json"
TRACKER_JSON = BASE_DIR / "tracker.json"
PDF_DIR = BASE_DIR / "pdfs"
HTML_FILE = BASE_DIR / "tracker.html"
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
PORT = 8765

_server: Optional[socketserver.TCPServer] = None

PDF_DIR.mkdir(exist_ok=True)


def get_gmail_service() -> Optional[Any]:
    """Return an authenticated Gmail API service, or None on missing credentials."""
    creds: Optional[Credentials] = None

    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CREDS_FILE.exists():
                rumps.alert(
                    title="Missing credentials.json",
                    message=(
                        "Place your Google OAuth credentials.json here:\n"
                        f"{CREDS_FILE}"
                    ),
                )
                return None
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_FILE), SCOPES)
            creds = flow.run_local_server(port=0)

        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds)


def _clean_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return re.sub(r"\s+", " ", value).strip() or None


def _parse_email_date(email_date_str: str) -> Optional[str]:
    try:
        parsed = email.utils.parsedate_to_datetime(email_date_str)
    except (TypeError, ValueError):
        return None
    if not parsed:
        return None
    return parsed.date().isoformat()


def _unwrap_link(href: str) -> str:
    """Unwrap common email redirect URLs so original Uber links are usable."""
    decoded = urllib.parse.unquote(href)
    parsed = urllib.parse.urlparse(decoded)
    query = urllib.parse.parse_qs(parsed.query)
    for key in ("url", "u", "q"):
        value = query.get(key, [None])[0]
        if value:
            return urllib.parse.unquote(value)
    return decoded


def parse_uber_email(html_body: str, email_date_str: str) -> dict[str, Any]:
    """Parse an Uber receipt HTML email into normalized receipt fields."""
    soup = BeautifulSoup(html_body, "html.parser")
    text = soup.get_text(separator="\n")
    compact_text = re.sub(r"[ \t\r\f\v]+", " ", text)

    month_names = (
        "January|February|March|April|May|June|July|August|September|"
        "October|November|December"
    )

    date_value = None
    date_match = re.search(
        rf"\b({month_names})\s+(\d{{1,2}}),?\s+(\d{{4}})\b",
        compact_text,
        re.IGNORECASE,
    )
    if date_match:
        try:
            parsed_date = datetime.datetime.strptime(
                " ".join(date_match.groups()),
                "%B %d %Y",
            )
            date_value = parsed_date.strftime("%Y-%m-%d")
        except ValueError:
            date_value = None
    if not date_value:
        date_value = _parse_email_date(email_date_str)

    time_value = None
    time_match = re.search(r"\b(\d{1,2}:\d{2}\s*(?:AM|PM))\b", text, re.IGNORECASE)
    if time_match:
        time_value = time_match.group(1).upper().replace(" ", "")

    amount = None
    amount_match = re.search(
        r"\bTotal\b[\s\S]{0,120}?\$\s*([\d,]+\.\d{2})",
        text,
        re.IGNORECASE,
    )
    if amount_match:
        amount = float(amount_match.group(1).replace(",", ""))
    else:
        amounts = [
            float(value.replace(",", ""))
            for value in re.findall(r"\$([\d,]+\.\d{2})", text)
        ]
        amount = max(amounts) if amounts else None

    trip_id = None
    trip_match = re.search(r"Trip ID[:\s]+([a-f0-9-]{20,})", text, re.IGNORECASE)
    if trip_match:
        trip_id = trip_match.group(1).strip()

    driver = None
    driver_match = re.search(
        r"You rode with\s+([A-Z][A-Za-z\s]+?)(?:\n|\s{2,}|\d|$)",
        text,
        re.IGNORECASE,
    )
    if driver_match:
        driver = _clean_text(driver_match.group(1))
        driver = driver.title() if driver else None

    trip_info = None
    trip_info_match = re.search(r"[\d.]+\s*miles?,\s*\d+\s*minutes?", text, re.I)
    if trip_info_match:
        trip_info = _clean_text(trip_info_match.group(0))

    pickup = None
    dropoff = None
    pickup, dropoff = extract_trip_addresses(text)
    if not pickup:
        address_matches = re.findall(
            r"\b\d{1,2}:\d{2}\s*(?:AM|PM)\b\s*\n+([^\n]+(?:,\s*[^\n]+){1,4})",
            text,
            re.IGNORECASE,
        )
        cleaned_addresses = [
            value
            for value in (_clean_text(address) for address in address_matches)
            if value and "$" not in value and "Uber" not in value
        ]
        if cleaned_addresses:
            pickup = cleaned_addresses[0]
        if len(cleaned_addresses) > 1:
            dropoff = cleaned_addresses[1]

    pdf_url = None
    for anchor in soup.find_all("a", href=True):
        href = _unwrap_link(anchor["href"])
        href_lower = href.lower()
        anchor_text = anchor.get_text(" ", strip=True).lower()
        looks_like_receipt = "receipt" in href_lower or "receipt" in anchor_text
        looks_like_pdf = (
            "pdf" in href_lower
            or "download" in href_lower
            or ("download" in anchor_text and "pdf" in anchor_text)
        )
        looks_like_download_pdf = "download" in anchor_text and "pdf" in anchor_text
        looks_like_trip_receipt = "riders.uber.com/trips/" in href_lower
        if (
            (looks_like_receipt and looks_like_pdf)
            or looks_like_download_pdf
            or looks_like_trip_receipt
        ):
            pdf_url = href
            break
    if not pdf_url and trip_id:
        pdf_url = f"https://riders.uber.com/trips/{trip_id}/receipt/pdf"

    return {
        "date": date_value,
        "time": time_value,
        "amount": amount,
        "trip_id": trip_id,
        "driver": driver,
        "pickup": pickup,
        "dropoff": dropoff,
        "trip_info": trip_info,
        "pdf_url": pdf_url,
    }


def is_true_uber_receipt(html_body: str, parsed: dict[str, Any]) -> bool:
    """Only accept final ride receipts, not interim charge summaries."""
    soup = BeautifulSoup(html_body, "html.parser")
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).lower()
    if "this is your charge summary" in text:
        return False
    if "not a payment receipt" in text:
        return False
    if not parsed.get("trip_id"):
        return False
    if "thanks for riding" not in text:
        return False
    return True


def extract_trip_addresses(text: str) -> tuple[Optional[str], Optional[str]]:
    """Extract pickup/dropoff from the Trip details section only."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    try:
        start = next(
            index for index, line in enumerate(lines) if line.lower() == "trip details"
        )
    except StopIteration:
        start = 0

    stop = len(lines)
    for index in range(start + 1, len(lines)):
        lowered = lines[index].lower()
        if lowered.startswith("you rode with") or lowered.startswith("trip id"):
            stop = index
            break

    section = lines[start:stop]
    addresses: list[str] = []
    seen: set[str] = set()
    time_pattern = re.compile(r"^\d{1,2}:\d{2}\s*(?:AM|PM)$", re.IGNORECASE)
    date_pattern = re.compile(r"^[A-Z][a-z]{2,8}\s+\d{1,2},\s+\d{4}", re.I)

    for index, line in enumerate(section[:-1]):
        if not time_pattern.match(line):
            continue
        candidate = _clean_text(section[index + 1])
        if not candidate or "," not in candidate:
            continue
        if date_pattern.match(candidate):
            continue
        if candidate.lower().startswith("license plate"):
            continue
        if candidate not in seen:
            addresses.append(candidate)
            seen.add(candidate)

    pickup = addresses[0] if addresses else None
    dropoff = addresses[1] if len(addresses) > 1 else None
    return pickup, dropoff


def download_pdf(pdf_url: str, filename: str) -> Optional[str]:
    """Download a receipt PDF and return its local path on success."""
    destination = PDF_DIR / filename
    if destination.exists():
        return str(destination)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }

    try:
        response = requests.get(
            pdf_url,
            headers=headers,
            timeout=20,
            allow_redirects=True,
        )
        if response.status_code == 200 and len(response.content) > 500:
            destination.write_bytes(response.content)
            return str(destination)
        print(
            "PDF download failed "
            f"({filename}): status={response.status_code}, bytes={len(response.content)}"
        )
    except requests.RequestException as exc:
        print(f"PDF download failed ({filename}): {exc}")

    return None


def find_receipt_by_id(tracker: dict[str, Any], receipt_id: int) -> Optional[dict[str, Any]]:
    """Return a receipt by its visible tracker ID."""
    for receipt in tracker["receipts"]:
        if receipt.get("id") == receipt_id:
            return receipt
    return None


def ride_datetime_from_text(value: Any) -> Optional[tuple[str, str]]:
    """Parse Uber's pickup timestamp text, e.g. 'Apr 28, 2026 , 10:42 AM'."""
    if not value:
        return None

    text = re.sub(r"\s+", " ", str(value)).strip()
    match = re.search(
        (
            r"\b([A-Z][a-z]{2,8})\s+(\d{1,2}),\s+(\d{4})\s*,?\s+"
            r"(\d{1,2}:\d{2})\s*(AM|PM)\b"
        ),
        text,
        re.IGNORECASE,
    )
    if not match:
        return None

    raw = " ".join(match.groups())
    for fmt in ("%b %d %Y %I:%M %p", "%B %d %Y %I:%M %p"):
        try:
            parsed = datetime.datetime.strptime(raw, fmt)
            return parsed.strftime("%Y-%m-%d"), parsed.strftime("%-I:%M%p")
        except ValueError:
            continue
    return None


def receipt_duplicate_key(receipt: dict[str, Any]) -> Optional[tuple[str, str, float]]:
    """Return a conservative same-ride key for receipts missing trip IDs."""
    ride_datetime = ride_datetime_from_text(receipt.get("pickup"))
    if ride_datetime:
        date_value, time_value = ride_datetime
    else:
        date_value = receipt.get("date")
        time_value = receipt.get("time")

    amount = receipt.get("amount")
    if not date_value or not time_value or amount is None:
        return None
    try:
        return str(date_value), str(time_value), round(float(amount), 2)
    except (TypeError, ValueError):
        return None


def receipt_quality(receipt: dict[str, Any]) -> int:
    """Score how complete a receipt is so duplicate cleanup keeps the richer row."""
    score = 0
    weighted_fields = {
        "trip_id": 8,
        "pdf_url": 6,
        "pdf_local": 4,
        "dropoff": 3,
        "pickup": 2,
        "driver": 2,
        "trip_info": 2,
        "amount": 1,
        "subject": 1,
    }
    for field, weight in weighted_fields.items():
        if receipt.get(field):
            score += weight
    return score


def merge_duplicate_receipts(
    keeper: dict[str, Any],
    duplicate: dict[str, Any],
) -> dict[str, Any]:
    """Merge useful state from a duplicate into the row we keep."""
    if receipt_quality(duplicate) > receipt_quality(keeper):
        keeper, duplicate = duplicate, keeper

    for key, value in duplicate.items():
        if key == "id":
            continue
        if key == "done":
            keeper["done"] = bool(keeper.get("done") or value)
        elif key == "filed_at":
            keeper["filed_at"] = keeper.get("filed_at") or value
        elif not keeper.get(key) and value:
            keeper[key] = value

    return keeper


def dedupe_receipts(tracker: dict[str, Any]) -> int:
    """Remove duplicate rides, preferring rows with trip/PDF details."""
    receipts = tracker.get("receipts", [])
    unique: list[dict[str, Any]] = []
    by_trip_id: dict[str, dict[str, Any]] = {}
    by_ride_key: dict[tuple[str, str, float], dict[str, Any]] = {}
    removed = 0

    for receipt in receipts:
        trip_id = receipt.get("trip_id")
        ride_key = receipt_duplicate_key(receipt)
        existing = None

        if trip_id and str(trip_id) in by_trip_id:
            existing = by_trip_id[str(trip_id)]
        elif ride_key and ride_key in by_ride_key:
            existing = by_ride_key[ride_key]

        if existing:
            merged = merge_duplicate_receipts(existing, receipt)
            if merged is not existing:
                index = unique.index(existing)
                unique[index] = merged
                existing = merged
            removed += 1
        else:
            unique.append(receipt)
            existing = receipt

        if existing.get("trip_id"):
            by_trip_id[str(existing["trip_id"])] = existing
        existing_key = receipt_duplicate_key(existing)
        if existing_key:
            by_ride_key[existing_key] = existing

    tracker["receipts"] = unique
    return removed


def remove_non_final_receipts(tracker: dict[str, Any]) -> int:
    """Drop rows that came from charge summaries or otherwise lack a Trip ID."""
    kept = []
    removed = 0
    for receipt in tracker.get("receipts", []):
        pickup_text = str(receipt.get("pickup") or "").lower()
        amount = receipt.get("amount")
        looks_like_update = "just a quick update" in pickup_text
        looks_like_zero_adjustment = amount in (0, 0.0, "0", "0.0", "0.00")
        if receipt.get("trip_id") and not looks_like_update and not looks_like_zero_adjustment:
            kept.append(receipt)
        else:
            removed += 1
    tracker["receipts"] = kept
    return removed


def refresh_receipt_from_gmail(receipt: dict[str, Any]) -> bool:
    """Refetch one Gmail message and update missing PDF/trip metadata if possible."""
    msg_id = receipt.get("msg_id")
    if not msg_id:
        return False

    service = get_gmail_service()
    if service is None:
        return False

    message = (
        service.users()
        .messages()
        .get(userId="me", id=str(msg_id), format="full")
        .execute()
    )
    payload = message.get("payload", {})
    headers = {
        header.get("name", "").lower(): header.get("value", "")
        for header in payload.get("headers", [])
    }
    html_body = _extract_html(payload)
    if not html_body:
        return False

    parsed = parse_uber_email(html_body, headers.get("date", ""))
    changed = False
    for key in (
        "date",
        "time",
        "amount",
        "trip_id",
        "driver",
        "pickup",
        "dropoff",
        "trip_info",
        "pdf_url",
    ):
        if not receipt.get(key) and parsed.get(key):
            receipt[key] = parsed[key]
            changed = True

    parsed_pdf_url = parsed.get("pdf_url")
    existing_pdf_url = str(receipt.get("pdf_url") or "")
    if parsed_pdf_url and "riders.uber.com/trips/" in existing_pdf_url:
        receipt["pdf_url"] = parsed_pdf_url
        changed = True

    trip_id = receipt.get("trip_id")
    if trip_id and str(receipt.get("name", "")).find(str(trip_id)[:8]) == -1:
        date_part = receipt.get("date") or "unknown"
        receipt["name"] = f"{date_part}_uber_{str(trip_id)[:8]}.pdf"
        changed = True

    return changed


def load_tracker() -> dict[str, Any]:
    """Load the local JSON store, creating a default shape when needed."""
    if TRACKER_JSON.exists():
        try:
            data = json.loads(TRACKER_JSON.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("receipts"), list):
                data.setdefault("last_sync", None)
                return data
        except json.JSONDecodeError:
            pass

    return {"receipts": [], "last_sync": None}


def sort_and_number(tracker: dict[str, Any]) -> None:
    tracker["receipts"].sort(key=lambda item: item.get("date") or "9999-99-99")
    for index, receipt in enumerate(tracker["receipts"], start=1):
        receipt["id"] = index


def save_tracker(data: dict[str, Any]) -> None:
    remove_non_final_receipts(data)
    dedupe_receipts(data)
    sort_and_number(data)
    TRACKER_JSON.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def clear_tracker_history(delete_pdfs: bool = True) -> int:
    """Reset tracker.json and optionally clear cached local PDFs."""
    deleted = 0
    if delete_pdfs and PDF_DIR.exists():
        for pdf_path in PDF_DIR.glob("*.pdf"):
            try:
                pdf_path.unlink()
                deleted += 1
            except OSError as exc:
                print(f"Could not delete cached PDF {pdf_path}: {exc}")

    save_tracker({"receipts": [], "last_sync": None})
    return deleted


def _extract_html(part: dict[str, Any]) -> Optional[str]:
    if part.get("mimeType") == "text/html":
        data = part.get("body", {}).get("data")
        if data:
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")

    for child in part.get("parts", []):
        child_html = _extract_html(child)
        if child_html:
            return child_html

    return None


def sync_receipts(since_date: str, log: Callable[[str], None] = print) -> bool:
    """Fetch all Uber receipt emails since YYYY/MM/DD and update tracker.json."""
    log("Connecting to Gmail...")
    try:
        service = get_gmail_service()
    except Exception as exc:  # Gmail auth can fail for several OAuth/network reasons.
        log(f"Gmail auth failed: {exc}")
        return False

    if service is None:
        log("Gmail auth failed - check credentials.json")
        return False

    query = f'from:noreply@uber.com subject:"trip with Uber" after:{since_date}'
    log(f"Searching: {query}")

    messages: list[dict[str, str]] = []
    page_token = None
    try:
        while True:
            request_args = {"userId": "me", "q": query, "maxResults": 500}
            if page_token:
                request_args["pageToken"] = page_token
            response = service.users().messages().list(**request_args).execute()
            messages.extend(response.get("messages", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                break
    except Exception as exc:
        log(f"Gmail search failed: {exc}")
        return False

    log(f"Found {len(messages)} Uber receipt email(s)")

    tracker = load_tracker()
    existing_msg_ids = {r.get("msg_id") for r in tracker["receipts"]}
    existing_trip_ids = {
        r.get("trip_id") for r in tracker["receipts"] if r.get("trip_id")
    }
    existing_ride_keys = {
        key
        for key in (receipt_duplicate_key(r) for r in tracker["receipts"])
        if key is not None
    }

    added = 0
    for index, message_ref in enumerate(messages, start=1):
        msg_id = message_ref["id"]
        if msg_id in existing_msg_ids:
            log(f"[{index}/{len(messages)}] Skipping duplicate email")
            continue

        log(f"[{index}/{len(messages)}] Parsing receipt email...")
        try:
            message = (
                service.users()
                .messages()
                .get(userId="me", id=msg_id, format="full")
                .execute()
            )
        except Exception as exc:
            log(f"  Message fetch failed: {exc}")
            continue

        payload = message.get("payload", {})
        headers = {
            header.get("name", "").lower(): header.get("value", "")
            for header in payload.get("headers", [])
        }
        email_date = headers.get("date", "")
        subject = headers.get("subject", "")
        html_body = _extract_html(payload)
        if not html_body:
            continue

        parsed = parse_uber_email(html_body, email_date)
        if not is_true_uber_receipt(html_body, parsed):
            log("  Skipping charge summary / non-final receipt")
            existing_msg_ids.add(msg_id)
            continue

        trip_id = parsed.get("trip_id")
        if trip_id and trip_id in existing_trip_ids:
            log("  Skipping duplicate trip")
            existing_msg_ids.add(msg_id)
            continue

        date_part = parsed.get("date") or "unknown"
        file_key = (trip_id or msg_id)[:8]
        pdf_name = f"{date_part}_uber_{file_key}.pdf"

        pdf_local = None
        if parsed.get("pdf_url"):
            log("  Downloading PDF...")
            pdf_local = download_pdf(str(parsed["pdf_url"]), pdf_name)

        receipt = {
            "id": 0,
            "msg_id": msg_id,
            "subject": subject,
            "name": pdf_name,
            "date": parsed.get("date"),
            "time": parsed.get("time"),
            "amount": parsed.get("amount"),
            "trip_id": trip_id,
            "driver": parsed.get("driver"),
            "pickup": parsed.get("pickup"),
            "dropoff": parsed.get("dropoff"),
            "trip_info": parsed.get("trip_info"),
            "pdf_url": parsed.get("pdf_url"),
            "pdf_local": pdf_local,
            "done": False,
            "filed_at": None,
        }

        receipt_key = receipt_duplicate_key(receipt)
        if receipt_key and receipt_key in existing_ride_keys:
            log("  Merging duplicate ride")
            tracker["receipts"].append(receipt)
            dedupe_receipts(tracker)
            existing_msg_ids.add(msg_id)
            continue

        tracker["receipts"].append(receipt)

        existing_msg_ids.add(msg_id)
        if trip_id:
            existing_trip_ids.add(trip_id)
        if receipt_key:
            existing_ride_keys.add(receipt_key)
        added += 1

    tracker["last_sync"] = datetime.datetime.now().isoformat()
    save_tracker(tracker)
    log(f"Sync complete - {added} new receipt(s) added")
    return True


class Handler(http.server.BaseHTTPRequestHandler):
    """HTTP handler for the local browser tracker."""

    def log_message(self, *args: Any) -> None:
        pass

    def _send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")

    def _send_json(self, obj: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self._send_cors()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html_message(self, title: str, message: str, status: int) -> None:
        safe_title = html.escape(title)
        safe_message = html.escape(message)
        body = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{safe_title}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      max-width: 560px;
      margin: 56px auto;
      padding: 0 20px;
      color: #1f2328;
      line-height: 1.5;
    }}
    a {{ color: #00666c; }}
  </style>
</head>
<body>
  <h1>{safe_title}</h1>
  <p>{safe_message}</p>
  <p><a href="/">Back to Uber Receipt Tracker</a></p>
</body>
</html>""".encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_pdf(self, pdf_path: Path, filename: str) -> None:
        body = pdf_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="{filename}"',
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(200)
        self._send_cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed_url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed_url.query)

        if parsed_url.path in ("/", "/tracker.html"):
            body = HTML_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed_url.path == "/tracker.json":
            if not TRACKER_JSON.exists():
                save_tracker({"receipts": [], "last_sync": None})
            body = TRACKER_JSON.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed_url.path == "/sync":
            since = query.get("since", [None])[0]
            if not since:
                self._send_json({"ok": False, "log": ["Missing since date"]}, 400)
                return
            log_lines: list[str] = []
            ok = sync_receipts(since, log=log_lines.append)
            self._send_json({"ok": ok, "log": log_lines})
            return

        if parsed_url.path == "/download":
            raw_id = query.get("id", [None])[0]
            try:
                receipt_id = int(raw_id or "")
            except ValueError:
                self._send_html_message(
                    "Receipt download unavailable",
                    "The receipt id in the URL is invalid.",
                    400,
                )
                return

            tracker = load_tracker()
            receipt = find_receipt_by_id(tracker, receipt_id)
            if not receipt:
                self._send_html_message(
                    "Receipt download unavailable",
                    "This receipt was not found in tracker.json.",
                    404,
                )
                return

            pdf_url_value = str(receipt.get("pdf_url") or "")
            should_refresh = (
                not receipt.get("pdf_url")
                or not receipt.get("trip_id")
                or "riders.uber.com/trips/" in pdf_url_value
            )
            if should_refresh:
                try:
                    if refresh_receipt_from_gmail(receipt):
                        save_tracker(tracker)
                except Exception as exc:
                    print(f"Could not refresh receipt {receipt_id} from Gmail: {exc}")

            if not receipt.get("pdf_url") and receipt.get("trip_id"):
                trip_id = str(receipt["trip_id"])
                receipt["pdf_url"] = f"https://riders.uber.com/trips/{trip_id}/receipt/pdf"
                save_tracker(tracker)

            filename = Path(str(receipt.get("name") or f"receipt_{receipt_id}.pdf")).name
            local_value = receipt.get("pdf_local")
            local_path = Path(str(local_value)) if local_value else PDF_DIR / filename

            if local_path.exists():
                self._send_pdf(local_path, filename)
                return

            pdf_url = receipt.get("pdf_url")
            if pdf_url:
                downloaded = download_pdf(str(pdf_url), filename)
                if downloaded:
                    receipt["pdf_local"] = downloaded
                    save_tracker(tracker)
                    self._send_pdf(Path(downloaded), filename)
                    return

                self.send_response(302)
                self.send_header("Location", str(pdf_url))
                self.end_headers()
                return

            self._send_html_message(
                "Original Uber PDF unavailable",
                (
                    "This receipt does not have an original Uber PDF link in "
                    "the email. Sync Gmail again, then try another receipt with "
                    "a Download PDF button."
                ),
                404,
            )
            return

        if parsed_url.path.startswith("/pdfs/"):
            filename = Path(urllib.parse.unquote(parsed_url.path[6:])).name
            pdf_path = PDF_DIR / filename
            if not pdf_path.exists():
                self.send_response(404)
                self.end_headers()
                return

            self._send_pdf(pdf_path, filename)
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:
        parsed_url = urllib.parse.urlparse(self.path)
        if parsed_url.path == "/clear":
            try:
                deleted = clear_tracker_history(delete_pdfs=True)
                self._send_json({"ok": True, "deleted_pdfs": deleted})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if parsed_url.path != "/save":
            self.send_response(404)
            self.end_headers()
            return

        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)

        try:
            patch = json.loads(body or b"{}")
            tracker = load_tracker()
            incoming = patch.get("receipts", [])

            if patch.get("replace"):
                by_id = {receipt["id"]: receipt for receipt in tracker["receipts"]}
                tracker["receipts"] = [
                    by_id[item["id"]]
                    for item in incoming
                    if item.get("id") in by_id
                ]

            receipt_by_id = {receipt["id"]: receipt for receipt in tracker["receipts"]}
            for item in incoming:
                receipt = receipt_by_id.get(item.get("id"))
                if receipt:
                    receipt["done"] = bool(item.get("done"))
                    receipt["filed_at"] = item.get("filed_at")

            save_tracker(tracker)
            self._send_json({"ok": True})
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, 500)


def start_server() -> None:
    """Start the local HTTP server once."""
    global _server
    if _server:
        return

    socketserver.TCPServer.allow_reuse_address = True
    try:
        _server = socketserver.TCPServer(("127.0.0.1", PORT), Handler)
    except OSError as exc:
        print(f"Could not start server on port {PORT}: {exc}")
        print("Port 8765 may be in use; change the PORT constant in app.py.")
        return

    thread = threading.Thread(target=_server.serve_forever, daemon=True)
    thread.start()
    print(f"Serving at http://127.0.0.1:{PORT}/")


class UberTrackerApp(rumps.App):
    """macOS menu bar wrapper."""

    def __init__(self) -> None:
        super().__init__("🧾", quit_button=None)
        self.sync_item = rumps.MenuItem("🔄  Sync Receipts...", callback=self.prompt_sync)
        self.menu = [
            rumps.MenuItem("📂  Open Tracker", callback=self.open_tracker),
            self.sync_item,
            None,
            rumps.MenuItem("Quit", callback=rumps.quit_application),
        ]
        start_server()

    def open_tracker(self, _: Any = None) -> None:
        webbrowser.open(f"http://127.0.0.1:{PORT}/")

    def prompt_sync(self, _: Any = None) -> None:
        default = (
            datetime.date.today() - datetime.timedelta(days=90)
        ).strftime("%Y/%m/%d")
        window = rumps.Window(
            title="Sync Uber Receipts from Gmail",
            message=(
                "Fetches ALL receipts (read + unread) from noreply@uber.com\n"
                "starting from the date below.\n\n"
                "Format: YYYY/MM/DD"
            ),
            default_text=default,
            ok="Sync",
            cancel="Cancel",
            dimensions=(280, 26),
        )
        response = window.run()
        if not response.clicked:
            return

        since = response.text.strip()
        try:
            datetime.datetime.strptime(since, "%Y/%m/%d")
        except ValueError:
            rumps.alert(
                "Invalid date",
                "Use format YYYY/MM/DD\nExample: 2026/01/01",
            )
            return

        self.title = "🔄"
        self.sync_item.title = "Syncing..."

        def run_sync() -> None:
            sync_receipts(since, log=print)
            self.title = "🧾"
            self.sync_item.title = "🔄  Sync Receipts..."

            tracker = load_tracker()
            total = len(tracker["receipts"])
            pending = sum(1 for receipt in tracker["receipts"] if not receipt["done"])
            rumps.notification(
                title="Uber Receipt Tracker",
                subtitle="Sync complete ✅",
                message=f"{total} total · {pending} pending reimbursement",
            )

        threading.Thread(target=run_sync, daemon=True).start()


if __name__ == "__main__":
    UberTrackerApp().run()
