"""Safe contact list parsing, validation, local storage, and CSV/JSON export."""

from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import re
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .config import (
    ALLOWED_ROLES,
    CONSENT_YES,
    MAX_CONTACTS_TOTAL,
    MAX_CSV_BYTES,
    MAX_IMPORT_ROWS,
    MAX_XLSX_BYTES,
    MAX_XLSX_UNZIPPED_BYTES,
    REQUIRED_COLUMNS,
)

PHONE_RE = re.compile(r"\D+")
SAFE_TEXT_MAX = 120
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_phone(raw: Any) -> str:
    """Normalize a phone number to digits (adds 91 for standard 10-digit Indian numbers)."""
    text = str(raw or "").strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    digits = PHONE_RE.sub("", text)
    if len(digits) == 10:
        digits = "91" + digits
    if not (8 <= len(digits) <= 15):
        raise ValueError("Phone must contain 8 to 15 digits (or a 10-digit local number).")
    return digits


def _clean_cell(value: Any, max_len: int = SAFE_TEXT_MAX) -> str:
    if value is None:
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text[:max_len]


def _csv_safe(value: Any) -> str:
    """Neutralize spreadsheet formula injection when exporting CSV files."""
    text = str(value if value is not None else "")
    if text.startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


class ContactStore:
    """Thread-safe local JSON store for uploaded test contacts and local preferences."""

    def __init__(self, store_path: Path) -> None:
        self.store_path = store_path
        self._lock = threading.Lock()
        self.store_path.parent.mkdir(parents=True, exist_ok=True)

    def _read_all(self) -> list[dict[str, Any]]:
        if not self.store_path.exists():
            return []
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return []
        return data if isinstance(data, list) else []

    def _write_all(self, rows: list[dict[str, Any]]) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.store_path)

    def list_contacts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._read_all()
        rows.sort(key=lambda r: (str(r.get("name", "")).lower(), str(r.get("phone", ""))))
        return rows

    def summary(self) -> dict[str, Any]:
        rows = self.list_contacts()
        local_opt_outs = sum(1 for r in rows if r.get("local_opt_out"))
        return {
            "total": len(rows),
            "active_local": len(rows) - local_opt_outs,
            "local_opt_outs": local_opt_outs,
            "enforced_by_bot": False,
        }

    def toggle_local_opt_out(self, phone: str) -> dict[str, Any]:
        """Toggle the LOCAL opt-out preference flag (does NOT alter live n8n behavior)."""
        normalized = normalize_phone(phone)
        with self._lock:
            rows = self._read_all()
            for row in rows:
                if row.get("phone") == normalized:
                    row["local_opt_out"] = not bool(row.get("local_opt_out"))
                    row["updated_at"] = _now_iso()
                    self._write_all(rows)
                    return dict(row)
        raise KeyError("Contact not found.")

    def delete_contact(self, phone: str) -> bool:
        normalized = normalize_phone(phone)
        with self._lock:
            rows = self._read_all()
            remaining = [r for r in rows if r.get("phone") != normalized]
            if len(remaining) == len(rows):
                return False
            self._write_all(remaining)
            return True

    def clear_all(self) -> int:
        with self._lock:
            rows = self._read_all()
            self._write_all([])
            return len(rows)

    def import_csv_text(self, text: str) -> dict[str, Any]:
        raw_bytes = text.encode("utf-8")
        if len(raw_bytes) > MAX_CSV_BYTES:
            raise ValueError(f"CSV content exceeds the {MAX_CSV_BYTES // 1024} KB limit.")
        if not text.strip():
            raise ValueError("CSV input is empty.")

        cleaned = text.lstrip("\ufeff")
        reader = csv.DictReader(io.StringIO(cleaned))
        if not reader.fieldnames:
            raise ValueError("CSV header row is missing.")

        headers = [h.strip().lower() for h in reader.fieldnames if h is not None]
        missing = [col for col in REQUIRED_COLUMNS if col not in headers]
        if missing:
            raise ValueError(
                f"Missing required column(s): {', '.join(missing)}. "
                f"Expected: {', '.join(REQUIRED_COLUMNS)}."
            )

        rows: list[tuple[int, dict[str, Any]]] = []
        for idx, row in enumerate(reader, start=2):
            if idx - 1 > MAX_IMPORT_ROWS:
                raise ValueError(f"Too many rows. Maximum {MAX_IMPORT_ROWS} rows per upload.")
            normalized_row = {
                (k.strip().lower() if isinstance(k, str) else ""): v for k, v in row.items()
            }
            if not any(_clean_cell(v) for v in normalized_row.values()):
                continue
            rows.append((idx, normalized_row))

        return self._validate_and_store(rows)

    def import_xlsx_bytes(self, content: bytes) -> dict[str, Any]:
        if len(content) > MAX_XLSX_BYTES:
            raise ValueError(f"XLSX file exceeds the {MAX_XLSX_BYTES // (1024 * 1024)} MB limit.")
        if not content:
            raise ValueError("Uploaded XLSX file is empty.")

        # Zip-bomb safeguard before passing bytes to openpyxl.
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                total_uncompressed = sum(info.file_size for info in zf.infolist())
                if total_uncompressed > MAX_XLSX_UNZIPPED_BYTES:
                    raise ValueError("XLSX expands beyond the safe 10 MB limit.")
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid XLSX file. Please upload a valid .xlsx workbook.") from exc

        try:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:
            raise ValueError("Could not read XLSX workbook. Ensure it is not password-protected.") from exc

        try:
            sheet = workbook.active
            row_iter = sheet.iter_rows(values_only=True)
            header_row = next(row_iter, None)
            if not header_row:
                raise ValueError("XLSX sheet is empty.")
            headers = [_clean_cell(h, 40).lower() for h in header_row]
            missing = [col for col in REQUIRED_COLUMNS if col not in headers]
            if missing:
                raise ValueError(
                    f"Missing required column(s): {', '.join(missing)}. "
                    f"Expected: {', '.join(REQUIRED_COLUMNS)}."
                )

            rows: list[tuple[int, dict[str, Any]]] = []
            for idx, values in enumerate(row_iter, start=2):
                if idx - 1 > MAX_IMPORT_ROWS:
                    raise ValueError(f"Too many rows. Maximum {MAX_IMPORT_ROWS} rows per upload.")
                mapped = {
                    headers[i]: (values[i] if i < len(values) else "")
                    for i in range(len(headers))
                    if headers[i]
                }
                if not any(_clean_cell(v) for v in mapped.values()):
                    continue
                rows.append((idx, mapped))
        finally:
            workbook.close()

        return self._validate_and_store(rows)

    def import_xlsx_base64(self, encoded: str) -> dict[str, Any]:
        if len(encoded) > (MAX_XLSX_BYTES * 4 // 3) + 1024:
            raise ValueError(f"XLSX upload exceeds the {MAX_XLSX_BYTES // (1024 * 1024)} MB limit.")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Invalid base64 upload payload.") from exc
        return self.import_xlsx_bytes(content)

    def _validate_and_store(self, rows: list[tuple[int, dict[str, Any]]]) -> dict[str, Any]:
        accepted_rows: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        seen_in_upload: set[str] = set()
        now = _now_iso()

        for line_no, row in rows:
            try:
                phone = normalize_phone(row.get("phone"))
            except ValueError as exc:
                rejected.append({"row": line_no, "reason": str(exc)})
                continue

            if phone in seen_in_upload:
                rejected.append({"row": line_no, "phone": phone, "reason": "Duplicate phone in upload."})
                continue

            name = _clean_cell(row.get("name"), 80)
            if not name:
                rejected.append({"row": line_no, "phone": phone, "reason": "Name is required."})
                continue

            role = _clean_cell(row.get("role"), 30).lower()
            if role not in ALLOWED_ROLES:
                allowed = ", ".join(sorted(ALLOWED_ROLES))
                rejected.append({"row": line_no, "phone": phone, "reason": f"Invalid role '{role}'. Allowed: {allowed}."})
                continue

            consent_raw = _clean_cell(row.get("consent"), 20).lower()
            if consent_raw not in CONSENT_YES:
                rejected.append({"row": line_no, "phone": phone, "reason": "Consent must be yes/true/1."})
                continue

            source = _clean_cell(row.get("source"), 120) or "manual upload"
            seen_in_upload.add(phone)
            accepted_rows.append(
                {
                    "phone": phone,
                    "name": name,
                    "role": role,
                    "consent": True,
                    "source": source,
                    "local_opt_out": False,
                    "imported_at": now,
                    "updated_at": now,
                }
            )

        with self._lock:
            existing = {r["phone"]: r for r in self._read_all() if isinstance(r, dict) and r.get("phone")}
            updated_count = 0
            added_count = 0

            for entry in accepted_rows:
                phone = entry["phone"]
                if phone in existing:
                    prev = existing[phone]
                    existing[phone] = {
                        **prev,
                        "name": entry["name"],
                        "role": entry["role"],
                        "consent": True,
                        "source": entry["source"],
                        "updated_at": now,
                    }
                    updated_count += 1
                else:
                    if len(existing) >= MAX_CONTACTS_TOTAL:
                        rejected.append(
                            {
                                "row": None,
                                "phone": phone,
                                "reason": f"Local contact limit ({MAX_CONTACTS_TOTAL}) reached.",
                            }
                        )
                        continue
                    existing[phone] = entry
                    added_count += 1

            self._write_all(list(existing.values()))

        return {
            "accepted": added_count + updated_count,
            "added": added_count,
            "updated": updated_count,
            "rejected": rejected,
            "total": len(existing),
            "enforcement_note": (
                "Contacts and opt-out toggles are stored locally only and are not enforced "
                "by the live n8n chatbot, which accepts any private chat."
            ),
        }

    def export_csv(self) -> str:
        """Export local contacts as formula-safe CSV (explicitly labels local_opt_out)."""
        rows = self.list_contacts()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["phone", "name", "role", "consent", "source", "local_opt_out_preference", "updated_at"])
        for row in rows:
            writer.writerow(
                [
                    _csv_safe(row.get("phone")),
                    _csv_safe(row.get("name")),
                    _csv_safe(row.get("role")),
                    "yes" if row.get("consent") else "no",
                    _csv_safe(row.get("source")),
                    "yes" if row.get("local_opt_out") else "no",
                    _csv_safe(row.get("updated_at")),
                ]
            )
        return buf.getvalue()
