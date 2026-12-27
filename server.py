"""Single startup entry point for the ATW WhatsApp Lab local dashboard.

Run from the project root:
    py -3.12 server.py
"""

from __future__ import annotations

import secrets
import time
import uuid
from typing import Any

import uvicorn
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from dashboard.activity_log import ActivityLog
from dashboard.config import (
    ALLOWED_CLIENTS,
    ALLOWED_HOSTS,
    BIND_HOST,
    BIND_PORT,
    MAX_CSV_BYTES,
    MAX_XLSX_BYTES,
    Settings,
    load_settings,
)
from dashboard.contacts import ContactStore
from dashboard.conversations import ConversationService
from dashboard.waha_client import WahaClient, WahaError


class CsvImportPayload(BaseModel):
    text: str = Field(max_length=MAX_CSV_BYTES)


class XlsxImportPayload(BaseModel):
    data: str = Field(max_length=(MAX_XLSX_BYTES * 4 // 3) + 1024)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Application factory so tests can inject isolated temp storage and mock clients."""
    cfg = settings or load_settings()
    token = secrets.token_urlsafe(32)

    activity = ActivityLog(cfg.activity_log_path, secrets=(*cfg.secrets, token))
    contacts = ContactStore(cfg.contacts_path)
    waha = WahaClient(cfg.waha_url, cfg.waha_api_key, session=cfg.waha_session)
    conversations = ConversationService(waha, cfg.n8n_url, cfg.n8n_api_key)

    app = FastAPI(title="ATW WhatsApp Lab Dashboard", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.token = token
    app.state.activity = activity
    app.state.contacts = contacts
    app.state.waha = waha
    app.state.conversations = conversations

    @app.middleware("http")
    async def security_and_audit(request: Request, call_next: Any) -> Response:
        started = time.monotonic()
        req_id = uuid.uuid4().hex[:12]
        status_code = 500
        client_host = request.client.host if request.client else ""
        host_header = request.headers.get("host", "")
        path = request.url.path

        try:
            if client_host and client_host not in ALLOWED_CLIENTS:
                response = JSONResponse({"detail": "Localhost access only."}, status_code=403)
            elif host_header and host_header not in ALLOWED_HOSTS:
                response = JSONResponse({"detail": "Invalid Host header."}, status_code=403)
            elif path.startswith("/api/") and not secrets.compare_digest(
                request.headers.get("X-Lab-Token", ""), token
            ):
                response = JSONResponse(
                    {"detail": "Session token mismatch. Reload the dashboard page."},
                    status_code=403,
                )
            else:
                response = await call_next(request)

            status_code = response.status_code
            response.headers["X-Request-Id"] = req_id
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' blob:; style-src 'self'; "
                "script-src 'self'; connect-src 'self'; frame-ancestors 'none';"
            )
            return response
        finally:
            # Never log binary QR bodies, query tokens, or headers.
            activity.record(
                "http.request",
                level="error" if status_code >= 500 else ("warn" if status_code >= 400 else "info"),
                id=req_id,
                method=request.method,
                path=path,
                status=status_code,
                ms=round((time.monotonic() - started) * 1000),
            )

    @app.exception_handler(ValueError)
    async def handle_value_error(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(WahaError)
    async def handle_waha_error(_request: Request, exc: WahaError) -> JSONResponse:
        http_status = exc.status_code if exc.status_code in {400, 404, 409, 422, 502, 503, 504} else 502
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=http_status)

    # ---------- Static frontend routes ----------

    @app.get("/")
    def index() -> Response:
        html = (cfg.web_dir / "index.html").read_text(encoding="utf-8")
        return Response(html.replace("__LAB_TOKEN__", token), media_type="text/html")

    @app.get("/style.css")
    def style_css() -> FileResponse:
        return FileResponse(cfg.web_dir / "style.css", media_type="text/css")

    @app.get("/api.js")
    def api_js() -> FileResponse:
        return FileResponse(cfg.web_dir / "api.js", media_type="application/javascript")

    @app.get("/app.js")
    def app_js() -> FileResponse:
        return FileResponse(cfg.web_dir / "app.js", media_type="application/javascript")

    # ---------- Status & WAHA session routes ----------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        waha_state: dict[str, Any]
        try:
            session = waha.session_status()
            version = waha.server_info()
            waha_state = {"reachable": True, "version": version.get("version"), "session": session}
        except WahaError as exc:
            waha_state = {
                "reachable": False,
                "error": str(exc),
                "code": exc.code,
                "session": {"session": cfg.waha_session, "status": "UNREACHABLE"},
            }

        return {
            "waha": waha_state,
            "n8n": conversations.n8n_health(),
            "contacts": contacts.summary(),
            "logs": activity.stats(),
            "links": {
                "waha_dashboard": cfg.waha_dashboard_url,
                "n8n": cfg.n8n_url,
            },
        }

    @app.get("/api/session")
    def get_session() -> dict[str, Any]:
        return waha.session_status()

    @app.post("/api/session/start")
    def start_session() -> dict[str, Any]:
        result = waha.start_session()
        activity.record("session.start", status=result.get("status"), action=result.get("action"))
        return result

    @app.get("/api/session/qr")
    def get_qr() -> Response:
        # QR binary image is returned directly and never logged.
        png_bytes = waha.qr_png()
        activity.record("session.qr_requested", size_bytes=len(png_bytes))
        return Response(png_bytes, media_type="image/png")

    # ---------- Contacts routes (local preferences only) ----------

    @app.get("/api/contacts")
    def list_contacts() -> dict[str, Any]:
        return {
            "items": contacts.list_contacts(),
            "summary": contacts.summary(),
            "enforcement_note": (
                "Local preferences only: the published n8n interactive menu currently "
                "accepts incoming private messages from any contact."
            ),
        }

    @app.post("/api/contacts/import")
    def import_contacts_csv(payload: CsvImportPayload) -> dict[str, Any]:
        result = contacts.import_csv_text(payload.text)
        activity.record(
            "contacts.import_csv",
            accepted=result["accepted"],
            rejected=len(result["rejected"]),
        )
        return result

    @app.post("/api/contacts/import-xlsx")
    def import_contacts_xlsx_json(payload: XlsxImportPayload) -> dict[str, Any]:
        result = contacts.import_xlsx_base64(payload.data)
        activity.record(
            "contacts.import_xlsx",
            accepted=result["accepted"],
            rejected=len(result["rejected"]),
        )
        return result

    @app.post("/api/contacts/upload")
    async def upload_contacts_file(file: UploadFile = File(...)) -> dict[str, Any]:
        filename = (file.filename or "").lower()
        data = await file.read(MAX_XLSX_BYTES + 1)
        if filename.endswith(".xlsx"):
            result = contacts.import_xlsx_bytes(data)
            kind = "xlsx"
        elif filename.endswith(".csv"):
            if len(data) > MAX_CSV_BYTES:
                raise ValueError(f"CSV file exceeds the {MAX_CSV_BYTES // 1024} KB limit.")
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValueError("CSV file must be UTF-8 encoded.") from exc
            result = contacts.import_csv_text(text)
            kind = "csv"
        else:
            raise ValueError("Only .csv and .xlsx files are supported.")
        activity.record(
            f"contacts.upload_{kind}",
            accepted=result["accepted"],
            rejected=len(result["rejected"]),
        )
        return result

    @app.post("/api/contacts/{phone}/toggle-opt-out")
    def toggle_opt_out(phone: str) -> dict[str, Any]:
        try:
            updated = contacts.toggle_local_opt_out(phone)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        activity.record(
            "contacts.local_opt_out_toggled",
            local_opt_out=bool(updated["local_opt_out"]),
        )
        return updated

    @app.delete("/api/contacts/{phone}")
    def remove_contact(phone: str) -> dict[str, Any]:
        if not contacts.delete_contact(phone):
            raise HTTPException(status_code=404, detail="Contact not found.")
        activity.record("contacts.deleted")
        return {"ok": True, "summary": contacts.summary()}

    @app.delete("/api/contacts")
    def clear_contacts() -> dict[str, Any]:
        removed = contacts.clear_all()
        activity.record("contacts.cleared", removed=removed)
        return {"ok": True, "removed": removed}

    @app.get("/api/contacts/template")
    def download_template() -> Response:
        if cfg.template_path.exists():
            content = cfg.template_path.read_text(encoding="utf-8")
        else:
            content = "phone,name,role,consent,source\n"
        return Response(
            content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="contacts_template.csv"'},
        )

    @app.get("/api/contacts/export")
    def export_contacts(format: str = Query("csv", pattern="^(csv|json)$")) -> Response:
        if format == "json":
            import json

            body = json.dumps(
                {
                    "scope": "local_preferences_only",
                    "enforced_by_n8n_bot": False,
                    "contacts": contacts.list_contacts(),
                },
                ensure_ascii=False,
                indent=2,
            )
            return Response(
                body,
                media_type="application/json",
                headers={"Content-Disposition": 'attachment; filename="atw-local-contacts.json"'},
            )
        return Response(
            contacts.export_csv(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="atw-local-contacts.csv"'},
        )

    # ---------- Read-only conversation tracking routes ----------

    @app.get("/api/conversations")
    def list_conversations(limit: int = Query(25, ge=1, le=100)) -> dict[str, Any]:
        return conversations.list_conversations(limit=limit)

    @app.get("/api/conversations/{chat_id}/messages")
    def get_conversation_messages(chat_id: str, limit: int = Query(30, ge=1, le=100)) -> dict[str, Any]:
        if len(chat_id) > 120 or "/" in chat_id:
            raise ValueError("Invalid chat ID.")
        return conversations.chat_messages(chat_id, limit=limit)

    # ---------- Persistent redacted activity logs ----------

    @app.get("/api/logs")
    def get_logs(
        limit: int = Query(100, ge=1, le=500),
        level: str | None = Query(None, pattern="^(info|warn|error)$"),
    ) -> dict[str, Any]:
        return {
            "items": activity.recent(limit=limit, level=level),
            "stats": activity.stats(),
        }

    return app


app = create_app()


if __name__ == "__main__":
    print(f"ATW WhatsApp Lab Dashboard running at http://{BIND_HOST}:{BIND_PORT}")
    print("Press Ctrl+C to stop. Docker services (WAHA & n8n) are managed separately.")
    uvicorn.run(app, host=BIND_HOST, port=BIND_PORT, log_level="warning")
