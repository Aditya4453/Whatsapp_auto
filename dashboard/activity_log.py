"""Persistent, timestamped JSONL activity logger with strict secret redaction."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import MAX_LOG_BYTES, MAX_LOG_ENTRIES

SENSITIVE_KEY_PARTS = (
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "x-api-key",
    "x-atw-n8n-key",
    "x-n8n-api-key",
    "x-lab-token",
    "password",
    "secret",
    "token",
    "credential",
    "encryption",
    "qr",
    "base64",
)

BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/]+=*", re.IGNORECASE)
DATA_URI_RE = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+")


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower().replace("_", "-")
    if normalized in {"x-api-key", "x-atw-n8n-key", "x-n8n-api-key", "x-lab-token"}:
        return True
    raw = key.strip().lower()
    return any(part in raw or part in normalized for part in SENSITIVE_KEY_PARTS)


class ActivityLog:
    """Thread-safe JSONL logger that persists redacted events to disk."""

    def __init__(
        self,
        log_path: Path,
        secrets: tuple[str, ...] = (),
        max_entries: int = MAX_LOG_ENTRIES,
        max_bytes: int = MAX_LOG_BYTES,
    ) -> None:
        self.log_path = log_path
        self._secrets = tuple(sorted(set(secrets), key=len, reverse=True))
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def redact_text(self, text: str) -> str:
        """Scrub known secret values, bearer tokens, and inline image data URIs."""
        out = DATA_URI_RE.sub("[REDACTED_IMAGE_DATA]", text)
        out = BEARER_RE.sub(r"\1[REDACTED]", out)
        for secret in self._secrets:
            if secret and secret in out:
                out = out.replace(secret, "[REDACTED]")
        if len(out) > 400:
            out = out[:400] + "…"
        return out

    def sanitize(self, value: Any) -> Any:
        """Recursively redact sensitive keys and values before writing to disk."""
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                ks = str(k)
                cleaned[ks] = "[REDACTED]" if _is_sensitive_key(ks) else self.sanitize(v)
            return cleaned
        if isinstance(value, (list, tuple)):
            return [self.sanitize(item) for item in value[:50]]
        if isinstance(value, bytes):
            return f"[BINARY {len(value)} bytes]"
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, (int, float, bool)) or value is None:
            return value
        return self.redact_text(str(value))

    def record(self, event: str, level: str = "info", **details: Any) -> dict[str, Any]:
        """Append a single redacted timestamped JSON event."""
        entry: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": level if level in {"info", "warn", "error"} else "info",
            "event": self.redact_text(event),
        }
        if details:
            entry["details"] = self.sanitize(details)

        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line)
            self._prune_if_needed()
        return entry

    def _prune_if_needed(self) -> None:
        """Keep the persistent log file bounded in both size and line count."""
        try:
            if self.log_path.stat().st_size <= self.max_bytes:
                return
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            kept = lines[-(self.max_entries // 2) :]
            tmp = self.log_path.with_suffix(".tmp")
            tmp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
            tmp.replace(self.log_path)
        except OSError:
            # Logging maintenance must never break API requests.
            pass

    def recent(self, limit: int = 100, level: str | None = None) -> list[dict[str, Any]]:
        """Return newest-first log entries, optionally filtered by level."""
        safe_limit = max(1, min(int(limit), 500))
        with self._lock:
            if not self.log_path.exists():
                return []
            raw_lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()

        entries: list[dict[str, Any]] = []
        for raw in reversed(raw_lines):
            if not raw.strip():
                continue
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if level and parsed.get("level") != level:
                continue
            entries.append(parsed)
            if len(entries) >= safe_limit:
                break
        return entries

    def stats(self) -> dict[str, Any]:
        """Return lightweight file metadata without exposing log contents."""
        with self._lock:
            if not self.log_path.exists():
                return {"file": self.log_path.name, "entries": 0, "size_bytes": 0}
            size = self.log_path.stat().st_size
            with self.log_path.open("r", encoding="utf-8", errors="replace") as fh:
                count = sum(1 for line in fh if line.strip())
            return {"file": self.log_path.name, "entries": count, "size_bytes": size}
