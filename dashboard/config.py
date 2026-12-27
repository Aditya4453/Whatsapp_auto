"""Project configuration using relative paths and local .env loading."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Project root is derived dynamically so the folder works on any drive or path.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = PROJECT_ROOT / "web"
RUNTIME_DIR = PROJECT_ROOT / "runtime"
CONTACTS_TEMPLATE_PATH = PROJECT_ROOT / "contacts_template.csv"
CONTACTS_STORE_PATH = RUNTIME_DIR / "contacts.json"
ACTIVITY_LOG_PATH = RUNTIME_DIR / "activity.log.jsonl"
ENV_PATH = PROJECT_ROOT / ".env"

# Network defaults (local loopback only)
BIND_HOST = os.getenv("ATW_DASHBOARD_HOST", "127.0.0.1")
BIND_PORT = int(os.getenv("ATW_DASHBOARD_PORT", "8765"))
ALLOWED_HOSTS = frozenset({
    f"127.0.0.1:{BIND_PORT}",
    f"localhost:{BIND_PORT}",
    "testserver",
})
ALLOWED_CLIENTS = frozenset({"127.0.0.1", "::1", "testclient"})

# Upload & storage safety limits
MAX_CSV_BYTES = 200 * 1024          # 200 KB
MAX_XLSX_BYTES = 1024 * 1024        # 1 MB
MAX_XLSX_UNZIPPED_BYTES = 10 * 1024 * 1024  # 10 MB zip-bomb guard
MAX_IMPORT_ROWS = 500
MAX_CONTACTS_TOTAL = 500
MAX_LOG_ENTRIES = 2000
MAX_LOG_BYTES = 2 * 1024 * 1024     # 2 MB
ALLOWED_ROLES = frozenset({"worker", "company", "home", "agent", "new"})
CONSENT_YES = frozenset({"yes", "y", "true", "1", "consented", "approved"})
DEFAULT_SESSION = "default"
REQUIRED_COLUMNS = ("phone", "name", "role", "consent", "source")


def load_env_file(path: Path = ENV_PATH) -> dict[str, str]:
    """Read key=value entries from a local .env file without mutating os.environ."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


@dataclass(frozen=True)
class Settings:
    """Resolved runtime settings loaded relative to PROJECT_ROOT."""

    waha_url: str
    waha_api_key: str
    waha_session: str
    n8n_url: str
    n8n_api_key: str
    n8n_webhook_key: str
    waha_dashboard_url: str
    contacts_path: Path = CONTACTS_STORE_PATH
    activity_log_path: Path = ACTIVITY_LOG_PATH
    template_path: Path = CONTACTS_TEMPLATE_PATH
    web_dir: Path = WEB_DIR
    secrets: tuple[str, ...] = field(default_factory=tuple)

    @property
    def waha_configured(self) -> bool:
        return bool(self.waha_api_key)

    @property
    def n8n_api_configured(self) -> bool:
        return bool(self.n8n_api_key)


def load_settings(env_path: Path = ENV_PATH) -> Settings:
    """Load settings from environment variables falling back to the project .env file."""
    file_env = load_env_file(env_path)

    def get(name: str, default: str = "") -> str:
        return os.getenv(name, file_env.get(name, default)).strip()

    waha_url = get("WAHA_URL", "http://127.0.0.1:3000").rstrip("/")
    n8n_url = get("N8N_URL", "http://127.0.0.1:5678").rstrip("/")
    waha_api_key = get("WAHA_API_KEY")
    n8n_api_key = get("N8N_API_KEY")
    n8n_webhook_key = get("ATW_N8N_KEY")
    waha_dashboard_password = get("WAHA_DASHBOARD_PASSWORD")
    n8n_encryption_key = get("ATW_N8N_ENCRYPTION_KEY")

    # Collect non-empty secrets so the activity logger can scrub them if ever seen.
    secrets = tuple(
        s
        for s in (
            waha_api_key,
            n8n_api_key,
            n8n_webhook_key,
            waha_dashboard_password,
            n8n_encryption_key,
        )
        if len(s) >= 6
    )

    return Settings(
        waha_url=waha_url,
        waha_api_key=waha_api_key,
        waha_session=get("WAHA_SESSION", DEFAULT_SESSION) or DEFAULT_SESSION,
        n8n_url=n8n_url,
        n8n_api_key=n8n_api_key,
        n8n_webhook_key=n8n_webhook_key,
        waha_dashboard_url=f"{waha_url}/dashboard",
        secrets=secrets,
    )
