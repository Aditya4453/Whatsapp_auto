"""Automated tests for the ATW WhatsApp Lab local dashboard."""

from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from openpyxl import Workbook

from dashboard.activity_log import ActivityLog
from dashboard.config import PROJECT_ROOT, Settings
from dashboard.contacts import ContactStore
from dashboard.conversations import ConversationService
from dashboard.waha_client import WahaClient
from server import create_app


def _make_xlsx_bytes(rows: list[list[object]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ActivityLogTests(unittest.TestCase):
    def test_persistent_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "activity.log.jsonl"
            secret = "super-secret-waha-key-12345"
            logger = ActivityLog(log_path, secrets=(secret,))
            logger.record(
                "test.event",
                api_key=secret,
                authorization="Bearer abc.def.ghi",
                qr_data="raw-qr-value",
                message=f"leaked {secret} inline",
                nested={"X-Api-Key": secret, "ok": "visible"},
            )
            raw = log_path.read_text(encoding="utf-8")
            self.assertNotIn(secret, raw)
            self.assertNotIn("abc.def.ghi", raw)
            self.assertNotIn("raw-qr-value", raw)
            self.assertIn("[REDACTED]", raw)
            recent = logger.recent(limit=5)
            self.assertEqual(len(recent), 1)
            self.assertEqual(recent[0]["details"]["nested"]["ok"], "visible")


class ContactStoreTests(unittest.TestCase):
    def test_csv_validation_dedupe_and_export_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ContactStore(Path(tmp) / "contacts.json")
            csv_text = (
                "phone,name,role,consent,source\n"
                "+91 98765 43210,=EVIL(),worker,yes,demo\n"
                "9876543210,Duplicate,worker,yes,demo\n"
                "919876543211,NoConsent,worker,no,demo\n"
                "919876543212,BadRole,admin,yes,demo\n"
                "abc,BadPhone,worker,yes,demo\n"
            )
            res = store.import_csv_text(csv_text)
            self.assertEqual(res["accepted"], 1)
            self.assertEqual(len(res["rejected"]), 4)
            self.assertIn("not", res["enforcement_note"].lower())

            exported = store.export_csv()
            self.assertIn("local_opt_out_preference", exported)
            self.assertIn("'=EVIL()", exported)
            self.assertNotIn("allowedChatIds", exported)

            toggled = store.toggle_local_opt_out("9876543210")
            self.assertTrue(toggled["local_opt_out"])
            self.assertFalse(store.summary()["enforced_by_bot"])

            self.assertTrue(store.delete_contact("9876543210"))
            self.assertEqual(store.list_contacts(), [])

    def test_xlsx_upload_and_bad_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ContactStore(Path(tmp) / "contacts.json")
            content = _make_xlsx_bytes([
                ["phone", "name", "role", "consent", "source"],
                ["9876543215", "Excel User", "company", "yes", "sheet"],
            ])
            res = store.import_xlsx_bytes(content)
            self.assertEqual(res["accepted"], 1)
            self.assertEqual(store.list_contacts()[0]["phone"], "919876543215")

            with self.assertRaises(ValueError):
                store.import_xlsx_bytes(b"not-a-valid-zip")

    def test_csv_size_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ContactStore(Path(tmp) / "contacts.json")
            huge = "phone,name,role,consent,source\n" + ("a" * 250_000)
            with self.assertRaises(ValueError):
                store.import_csv_text(huge)


class ConversationServiceTests(unittest.TestCase):
    def test_store_disabled_and_n8n_not_configured(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/default/chats":
                return httpx.Response(
                    400,
                    json={"message": 'Enable NOWEB store "config.noweb.store.enabled=True"'},
                )
            return httpx.Response(404)

        mock = httpx.Client(transport=httpx.MockTransport(handler))
        waha = WahaClient("http://127.0.0.1:3000", "test-key", client=mock)
        svc = ConversationService(waha, "http://127.0.0.1:5678", n8n_api_key="", http_client=mock)
        data = svc.list_conversations()
        self.assertEqual(data["waha"]["status"], "unavailable")
        self.assertIn("NOWEB store", data["waha"]["reason"])
        self.assertEqual(data["n8n"]["status"], "not_configured")

    def test_available_waha_and_n8n_conversations(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/default/chats":
                return httpx.Response(200, json=[{
                    "id": "919876543210@c.us",
                    "name": "Demo Tester",
                    "timestamp": 1735300000,
                    "lastMessage": {"body": "Hello", "timestamp": 1735300000},
                }])
            if req.url.path in (
                "/api/default/chats/919876543210%40c.us/messages",
                "/api/default/chats/919876543210@c.us/messages",
            ):
                return httpx.Response(200, json=[{
                    "id": "m1",
                    "fromMe": False,
                    "body": "Hello",
                    "timestamp": 1735300000,
                }])
            if req.url.path == "/api/v1/executions":
                return httpx.Response(200, json={"data": [{
                    "id": "42",
                    "status": "success",
                    "mode": "webhook",
                    "startedAt": "2026-12-27T09:00:00Z",
                }]})
            return httpx.Response(404)

        mock = httpx.Client(transport=httpx.MockTransport(handler))
        waha = WahaClient("http://127.0.0.1:3000", "test-key", client=mock)
        svc = ConversationService(waha, "http://127.0.0.1:5678", n8n_api_key="n8n-secret", http_client=mock)

        conv = svc.list_conversations()
        self.assertEqual(conv["waha"]["status"], "available")
        self.assertEqual(conv["waha"]["count"], 1)
        self.assertEqual(conv["n8n"]["status"], "available")
        self.assertEqual(conv["n8n"]["executions"][0]["id"], "42")

        msgs = svc.chat_messages("919876543210@c.us")
        self.assertEqual(msgs["status"], "available")
        self.assertEqual(msgs["messages"][0]["direction"], "incoming")


class DashboardApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        settings = Settings(
            waha_url="http://127.0.0.1:3000",
            waha_api_key="fake-waha-key",
            waha_session="default",
            n8n_url="http://127.0.0.1:5678",
            n8n_api_key="",
            n8n_webhook_key="fake-webhook-key",
            waha_dashboard_url="http://127.0.0.1:3000/dashboard",
            contacts_path=root / "contacts.json",
            activity_log_path=root / "activity.log.jsonl",
            template_path=PROJECT_ROOT / "contacts_template.csv",
            web_dir=PROJECT_ROOT / "web",
            secrets=("fake-waha-key", "fake-webhook-key"),
        )
        self.app = create_app(settings)
        self.client = TestClient(self.app)
        self.headers = {"X-Lab-Token": self.app.state.token}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_static_assets_and_security_headers(self) -> None:
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(self.app.state.token, res.text)
        self.assertNotIn("allowedChatIds", res.text)
        self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("default-src 'self'", res.headers.get("Content-Security-Policy", ""))

        for asset in ("/style.css", "/api.js", "/app.js"):
            self.assertEqual(self.client.get(asset).status_code, 200)

    def test_auth_and_host_checks(self) -> None:
        self.assertEqual(self.client.get("/api/contacts").status_code, 403)
        self.assertEqual(self.client.get("/api/contacts", headers={"X-Lab-Token": "wrong"}).status_code, 403)
        self.assertEqual(self.client.get("/", headers={"Host": "evil.example"}).status_code, 403)

    def test_contacts_routes_end_to_end(self) -> None:
        csv_body = "phone,name,role,consent,source\n9876543210,Asha,worker,yes,demo\n"
        res = self.client.post("/api/contacts/import", headers=self.headers, json={"text": csv_body})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["accepted"], 1)

        xlsx = _make_xlsx_bytes([
            ["phone", "name", "role", "consent", "source"],
            ["9876543211", "Ravi", "agent", "yes", "sheet"],
        ])
        res_up = self.client.post(
            "/api/contacts/upload",
            headers=self.headers,
            files={"file": ("list.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(res_up.status_code, 200)
        self.assertEqual(res_up.json()["accepted"], 1)

        res_b64 = self.client.post(
            "/api/contacts/import-xlsx",
            headers=self.headers,
            json={"data": base64.b64encode(xlsx).decode()},
        )
        self.assertEqual(res_b64.status_code, 200)

        listing = self.client.get("/api/contacts", headers=self.headers).json()
        self.assertEqual(listing["summary"]["total"], 2)
        self.assertFalse(listing["summary"]["enforced_by_bot"])

        tog = self.client.post("/api/contacts/919876543210/toggle-opt-out", headers=self.headers)
        self.assertEqual(tog.status_code, 200)
        self.assertTrue(tog.json()["local_opt_out"])

        tpl = self.client.get("/api/contacts/template", headers=self.headers)
        self.assertEqual(tpl.status_code, 200)
        self.assertIn("phone,name,role,consent,source", tpl.text)

        exp_json = self.client.get("/api/contacts/export?format=json", headers=self.headers)
        self.assertEqual(exp_json.status_code, 200)
        self.assertFalse(json.loads(exp_json.text)["enforced_by_n8n_bot"])
        self.assertNotIn("allowedChatIds", exp_json.text)

        exp_csv = self.client.get("/api/contacts/export?format=csv", headers=self.headers)
        self.assertEqual(exp_csv.status_code, 200)
        self.assertIn("local_opt_out_preference", exp_csv.text)

        self.assertEqual(self.client.delete("/api/contacts/919876543210", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.delete("/api/contacts", headers=self.headers).status_code, 200)

    def test_logs_endpoint_never_leaks_secrets(self) -> None:
        self.client.get("/api/contacts", headers=self.headers)
        logs = self.client.get("/api/logs?limit=20", headers=self.headers).json()
        raw = json.dumps(logs)
        self.assertGreater(logs["stats"]["entries"], 0)
        self.assertNotIn("fake-waha-key", raw)
        self.assertNotIn(self.app.state.token, raw)


if __name__ == "__main__":
    unittest.main()
