"""Read-only conversation tracking from WAHA and optional n8n executions."""

from __future__ import annotations

from typing import Any

import httpx

from .waha_client import WahaClient, WahaError


def _chat_id_str(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        return str(raw.get("_serialized") or raw.get("user") or "")
    return ""


def _normalize_waha_chat(raw: dict[str, Any]) -> dict[str, Any]:
    last = raw.get("lastMessage") if isinstance(raw.get("lastMessage"), dict) else {}
    return {
        "id": _chat_id_str(raw.get("id")),
        "name": raw.get("name") or raw.get("pushName") or _chat_id_str(raw.get("id")),
        "unread_count": int(raw.get("unreadCount") or 0),
        "timestamp": raw.get("timestamp") or last.get("timestamp"),
        "last_message": (last.get("body") or "")[:160],
        "is_group": _chat_id_str(raw.get("id")).endswith("@g.us"),
    }


def _normalize_waha_message(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(raw.get("id") or ""),
        "direction": "outgoing" if raw.get("fromMe") else "incoming",
        "timestamp": raw.get("timestamp"),
        "body": (raw.get("body") or "")[:1000],
        "has_media": bool(raw.get("hasMedia")),
        "source": raw.get("source") or "waha",
    }


class ConversationService:
    """Read-only aggregator over WAHA chats and (optionally) n8n execution logs."""

    def __init__(
        self,
        waha: WahaClient,
        n8n_url: str,
        n8n_api_key: str = "",
        timeout: float = 8.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.waha = waha
        self.n8n_url = n8n_url.rstrip("/")
        self.n8n_api_key = n8n_api_key
        self.timeout = timeout
        self._http = http_client

    def _get(self, url: str, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None) -> httpx.Response:
        if self._http is not None:
            return self._http.get(url, headers=headers, params=params)
        with httpx.Client(timeout=self.timeout) as client:
            return client.get(url, headers=headers, params=params)

    def n8n_health(self) -> dict[str, Any]:
        """Check whether n8n responds on /healthz (does not expose workflow internals)."""
        try:
            res = self._get(f"{self.n8n_url}/healthz")
            ok = res.status_code == 200
            return {
                "reachable": ok,
                "status": "ok" if ok else f"http_{res.status_code}",
                "url": self.n8n_url,
                "executions_api": "configured" if self.n8n_api_key else "not_configured",
            }
        except httpx.HTTPError:
            return {
                "reachable": False,
                "status": "unreachable",
                "url": self.n8n_url,
                "executions_api": "configured" if self.n8n_api_key else "not_configured",
            }

    def list_conversations(self, limit: int = 25) -> dict[str, Any]:
        """Collect available read-only conversation data and explicitly mark gaps."""
        waha_source: dict[str, Any] = {"status": "unavailable", "chats": [], "reason": None}
        try:
            raw_chats = self.waha.list_chats(limit=limit)
            chats = [_normalize_waha_chat(c) for c in raw_chats if isinstance(c, dict)]
            chats = [c for c in chats if c["id"]]
            chats.sort(key=lambda c: c.get("timestamp") or 0, reverse=True)
            waha_source = {
                "status": "available",
                "chats": chats,
                "count": len(chats),
                "reason": None,
            }
        except WahaError as exc:
            reason = str(exc)
            if exc.code == "store_disabled":
                reason = (
                    "WAHA NOWEB store is disabled on the currently running session, "
                    "so live chat history cannot be read without enabling the store on a session restart. "
                    "The running session was intentionally left untouched."
                )
            waha_source = {
                "status": "unavailable",
                "code": exc.code,
                "chats": [],
                "count": 0,
                "reason": reason,
            }

        n8n_source = self._fetch_n8n_executions(limit=min(limit, 25))
        return {
            "read_only": True,
            "waha": waha_source,
            "n8n": n8n_source,
        }

    def chat_messages(self, chat_id: str, limit: int = 30) -> dict[str, Any]:
        """Fetch read-only messages for one WAHA chat ID."""
        try:
            raw_messages = self.waha.list_messages(chat_id=chat_id, limit=limit)
            messages = [_normalize_waha_message(m) for m in raw_messages if isinstance(m, dict)]
            messages.sort(key=lambda m: m.get("timestamp") or 0)
            return {
                "status": "available",
                "chat_id": chat_id,
                "messages": messages,
                "count": len(messages),
                "reason": None,
            }
        except WahaError as exc:
            return {
                "status": "unavailable",
                "code": exc.code,
                "chat_id": chat_id,
                "messages": [],
                "count": 0,
                "reason": str(exc),
            }

    def _fetch_n8n_executions(self, limit: int = 20) -> dict[str, Any]:
        """Read-only summary of recent n8n executions when N8N_API_KEY is configured."""
        if not self.n8n_api_key:
            return {
                "status": "not_configured",
                "executions": [],
                "count": 0,
                "reason": (
                    "N8N_API_KEY is not set in .env, so n8n execution traces cannot be queried here. "
                    "You can still inspect them directly inside n8n → Executions."
                ),
            }

        try:
            res = self._get(
                f"{self.n8n_url}/api/v1/executions",
                headers={"X-N8N-API-KEY": self.n8n_api_key},
                params={"limit": max(1, min(limit, 50))},
            )
        except httpx.HTTPError:
            return {
                "status": "unavailable",
                "executions": [],
                "count": 0,
                "reason": "Could not reach n8n REST API.",
            }

        if res.status_code in (401, 403):
            return {
                "status": "unavailable",
                "executions": [],
                "count": 0,
                "reason": "n8n rejected N8N_API_KEY (HTTP 401/403).",
            }
        if res.status_code != 200:
            return {
                "status": "unavailable",
                "executions": [],
                "count": 0,
                "reason": f"n8n executions endpoint returned HTTP {res.status_code}.",
            }

        payload = res.json()
        raw_items = payload.get("data", []) if isinstance(payload, dict) else []
        executions = [
            {
                "id": str(item.get("id") or ""),
                "status": item.get("status") or ("error" if item.get("stoppedAt") and not item.get("finished") else "unknown"),
                "mode": item.get("mode") or "",
                "started_at": item.get("startedAt"),
                "stopped_at": item.get("stoppedAt"),
                "workflow_id": str(item.get("workflowId") or ""),
            }
            for item in raw_items
            if isinstance(item, dict)
        ]
        return {
            "status": "available",
            "executions": executions,
            "count": len(executions),
            "reason": None,
        }
