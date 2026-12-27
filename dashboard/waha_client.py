"""Server-side WAHA HTTP client. Never exposes WAHA_API_KEY to the browser."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx


class WahaError(RuntimeError):
    """Safe error raised when WAHA cannot fulfill a request."""

    def __init__(self, message: str, status_code: int | None = None, code: str = "waha_error") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class WahaClient:
    """Thin client for WAHA status, session linking, QR retrieval, and read-only chats."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        session: str = "default",
        timeout: float = 12.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.session = session
        self.timeout = timeout
        self._client = client

    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.api_key} if self.api_key else {}

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self.api_key:
            raise WahaError(
                "WAHA_API_KEY is missing from .env. Add it locally to connect.",
                status_code=503,
                code="missing_api_key",
            )
        headers = {**self._headers(), **kwargs.pop("headers", {})}
        try:
            if self._client is not None:
                return self._client.request(method, f"{self.base_url}{path}", headers=headers, **kwargs)
            with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
                return client.request(method, path, headers=headers, **kwargs)
        except httpx.TimeoutException as exc:
            raise WahaError(
                "WAHA timed out. Check that the WAHA container is running on port 3000.",
                status_code=504,
                code="timeout",
            ) from exc
        except httpx.ConnectError as exc:
            raise WahaError(
                "Could not reach WAHA. Start Docker Desktop and the ATW Compose stack.",
                status_code=502,
                code="unreachable",
            ) from exc
        except httpx.HTTPError as exc:
            raise WahaError(
                f"WAHA request failed ({type(exc).__name__}).",
                status_code=502,
                code="network_error",
            ) from exc

    @staticmethod
    def _error_message(response: httpx.Response, fallback: str) -> str:
        try:
            data = response.json()
            if isinstance(data, dict) and data.get("message"):
                return str(data["message"])[:300]
        except ValueError:
            pass
        return fallback

    def server_info(self) -> dict[str, Any]:
        """Fetch non-sensitive WAHA version and engine details."""
        res = self._request("GET", "/api/server/version")
        if res.status_code != 200:
            raise WahaError(
                self._error_message(res, f"WAHA returned HTTP {res.status_code}."),
                status_code=res.status_code,
            )
        data = res.json()
        return {
            "version": data.get("version"),
            "engine": data.get("engine"),
            "tier": data.get("tier"),
        }

    def session_status(self) -> dict[str, Any]:
        """Return safe session status without webhook headers or credentials."""
        res = self._request("GET", f"/api/sessions/{quote(self.session, safe='')}")
        if res.status_code == 404:
            return {
                "session": self.session,
                "status": "STOPPED",
                "engine": None,
                "account": None,
                "noweb_store_enabled": False,
                "exists": False,
            }
        if res.status_code != 200:
            raise WahaError(
                self._error_message(res, f"WAHA session check returned HTTP {res.status_code}."),
                status_code=res.status_code,
            )
        data = res.json()
        me = data.get("me") if isinstance(data.get("me"), dict) else None
        engine_info = data.get("engine") if isinstance(data.get("engine"), dict) else {}
        config = data.get("config") if isinstance(data.get("config"), dict) else {}
        noweb_cfg = config.get("noweb") if isinstance(config.get("noweb"), dict) else {}
        store_cfg = noweb_cfg.get("store") if isinstance(noweb_cfg.get("store"), dict) else {}

        # Expose only safe display metadata (never webhook headers or internal tokens).
        safe_account = None
        if me:
            safe_account = {
                "id": me.get("id"),
                "push_name": me.get("pushName") or me.get("name"),
            }

        return {
            "session": data.get("name", self.session),
            "status": str(data.get("status", "UNKNOWN")),
            "engine": engine_info.get("engine") if isinstance(engine_info, dict) else None,
            "account": safe_account,
            "noweb_store_enabled": bool(store_cfg.get("enabled")),
            "exists": True,
        }

    def start_session(self) -> dict[str, Any]:
        """Start the configured WAHA session if it is not already WORKING."""
        current = self.session_status()
        if current["status"] == "WORKING":
            return {**current, "action": "already_working"}

        if current["exists"]:
            res = self._request("POST", f"/api/sessions/{quote(self.session, safe='')}/start")
        else:
            res = self._request("POST", "/api/sessions/start", json={"name": self.session})

        if res.status_code not in (200, 201):
            raise WahaError(
                self._error_message(res, f"Could not start WAHA session (HTTP {res.status_code})."),
                status_code=res.status_code,
            )
        return {**self.session_status(), "action": "started"}

    def qr_png(self) -> bytes:
        """Fetch the raw QR PNG bytes for linking a WhatsApp device."""
        res = self._request(
            "GET",
            f"/api/{quote(self.session, safe='')}/auth/qr",
            params={"format": "image"},
            headers={"Accept": "image/png"},
        )
        if res.status_code != 200:
            raise WahaError(
                self._error_message(
                    res,
                    "QR code is not available right now. Start the session and try again if status is SCAN_QR_CODE.",
                ),
                status_code=res.status_code,
                code="qr_unavailable",
            )
        content_type = res.headers.get("content-type", "")
        if "image/" not in content_type or not res.content:
            raise WahaError(
                "WAHA did not return a QR image. Check session status first.",
                status_code=502,
                code="qr_invalid",
            )
        return res.content

    def list_chats(self, limit: int = 25) -> list[dict[str, Any]]:
        """Read-only chat listing from WAHA (requires NOWEB store when using NOWEB engine)."""
        safe_limit = max(1, min(int(limit), 100))
        res = self._request(
            "GET",
            f"/api/{quote(self.session, safe='')}/chats",
            params={"limit": safe_limit},
        )
        if res.status_code != 200:
            msg = self._error_message(res, f"WAHA chats endpoint returned HTTP {res.status_code}.")
            code = "store_disabled" if "noweb store" in msg.lower() else "chats_unavailable"
            raise WahaError(msg, status_code=res.status_code, code=code)
        raw = res.json()
        return raw if isinstance(raw, list) else []

    def list_messages(self, chat_id: str, limit: int = 30) -> list[dict[str, Any]]:
        """Read-only message history for a specific chat ID."""
        safe_limit = max(1, min(int(limit), 100))
        res = self._request(
            "GET",
            f"/api/{quote(self.session, safe='')}/chats/{quote(chat_id, safe='')}/messages",
            params={"limit": safe_limit},
        )
        if res.status_code != 200:
            msg = self._error_message(res, f"WAHA messages endpoint returned HTTP {res.status_code}.")
            code = "store_disabled" if "noweb store" in msg.lower() else "messages_unavailable"
            raise WahaError(msg, status_code=res.status_code, code=code)
        raw = res.json()
        return raw if isinstance(raw, list) else []
