# ATW WhatsApp Lab

Local Windows proof of concept for an interactive English WhatsApp service menu powered by **WAHA (`NOWEB`)** and **n8n**, paired with an optional minimal local dashboard for health checks, QR linking, contact list validation, read-only conversation status, and redacted activity logs.

> The current demo replies with placeholder responses only. No paid AI API, Ollama, GPU, or Node.js build step is required.

---

## Architecture

```mermaid
flowchart LR
    U["WhatsApp User (test phone)"] -->|Incoming message| W["WAHA NOWEB (:3000)"]
    W -->|POST + X-ATW-N8N-Key| N["n8n (:5678)<br/>4-node menu workflow"]
    N -->|"/api/sendList or /api/sendText<br/>(X-Api-Key)"| W
    W -->|Menu / reply| U

    B["Browser (127.0.0.1:8765)"] <-->|X-Lab-Token| S["server.py<br/>Single startup file"]
    S --> D["dashboard/*<br/>config · waha_client · contacts<br/>conversations · activity_log"]
    S -->|Static no-build UI| F["web/*<br/>index · style · api · app"]
    D -->|Session, QR, read-only chats| W
    D -->|Health + optional executions| N
    D -->|Atomic local storage & redacted logs| R[("runtime/<br/>contacts.json · activity.log.jsonl")]
```

| Layer | Files | Purpose |
| --- | --- | --- |
| Docker stack | `compose.yaml`, `compose.n8n.yaml`, `compose.interactive.yaml` | Runs WAHA (`NOWEB`) and n8n with persistent volumes |
| Chatbot workflow | `ATW_Interactive_Menu.json` | 4-node n8n flow: receive → match greeting/service → dedupe → reply |
| One-click launcher | `start.bat` | Auto-creates `.env` if missing, checks Docker, starts containers, installs missing Python deps, prints links, runs dashboard |
| Dashboard server | `server.py`, `dashboard/*.py` | Single-entry FastAPI server (relative paths, server-side API keys, redacted logs) |
| Dashboard UI | `web/index.html`, `style.css`, `api.js`, `app.js` | Minimal 5-tab no-build interface served by `server.py` |
| Sample schema | `contacts_template.csv` | Reference columns: `phone,name,role,consent,source` |
| Tests | `tests/test_dashboard.py` | Isolated unit and API tests using temp storage and mocks |

---

## Quick start (`start.bat`)

### Prerequisites
- Windows with **Docker Desktop** (Linux containers mode)
- **Python 3.12** (only needed for the optional companion dashboard)

### Run everything in one click
Double-click **`start.bat`** or run it from PowerShell in the project folder:

```powershell
.\start.bat
```

### Exact commands executed by `start.bat`

| Step | Command / check | Purpose |
| --- | --- | --- |
| 1 | `if not exist ".env"` + PowerShell CSPRNG | Creates `.env` with 4 random 32-byte hex secrets if missing (never prints values or overwrites an existing `.env`) |
| 2 | `docker info --format "{{.OSType}}"` | Confirms Docker Desktop is running with `linux` containers |
| 3 | `docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml up -d --pull never` | Starts existing WAHA and n8n containers without recreating volumes or pulling images |
| 4 | `docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml ps` | Prints running container status |
| 5 | `py -3.12 -c "import fastapi, uvicorn, httpx, openpyxl, pydantic, multipart"` | Checks dashboard packages (falls back to `python` if needed); runs `pip install -r requirements.txt` only if a package is missing |
| 6 | Prints all local URLs | Displays the exact links from the section below |
| 7 | `py -3.12 server.py` | Launches the companion dashboard on `http://127.0.0.1:8765` |

> Press `Ctrl+C` in the terminal to stop the dashboard. Docker containers (`waha` and `n8n`) keep running.

---

## Local links

After `start.bat` finishes starting the services, the terminal displays these links:

| Service | URL | Notes |
| --- | --- | --- |
| **Companion Dashboard** | <http://127.0.0.1:8765> | Main 5-tab UI (Status, Connect, Contacts, Conversations, Logs) |
| **WAHA Dashboard** | <http://localhost:3000/dashboard> | Username: `lab` · Password: `WAHA_DASHBOARD_PASSWORD` from `.env` |
| **WAHA Swagger Docs** | <http://localhost:3000/swagger> | Optional API explorer (same `lab` credentials) |
| **n8n Workflow Editor** | <http://localhost:5678> | Inspect, publish, and view workflow executions |
| **n8n Health Check** | <http://127.0.0.1:5678/healthz> | Expected response: `{"status":"ok"}` |
| **Internal Webhook** | `http://n8n:5678/webhook/atw-interactive-menu` | Docker-internal URL used by WAHA only (not for browsers) |

---

## What to do after local launch

1. **Open the Companion Dashboard** at <http://127.0.0.1:8765> (**01 · Status**).
   - Confirm both **WAHA** and **n8n** show green/online indicators.
2. **Check the WhatsApp link** (**02 · Connect**).
   - If status is already **`WORKING`**, do **not** scan the QR code again.
   - Otherwise click **Start session**, then **Show / refresh QR**, and scan it on your dedicated test phone: **WhatsApp → Linked devices → Link a device**.
3. **Verify the workflow in n8n** (<http://localhost:5678>).
   - Open **ATW - Interactive English Menu** and confirm it is **published**.
   - Keep any older workflows deactivated.
4. **Test the WhatsApp bot** from a separate consenting phone.
   - Send `Hello`, `Hi`, or `Hey`.
   - Tap **Choose a service** and select **Nearby jobs**.
   - Expected reply:
     ```text
     You selected: Nearby jobs

     Fetching this…
     (Test: ATW data is not connected yet.)

     Type Hi to return to the menu.
     ```
   - Fallback if the native list does not render: send `menu text`, then `ATW 1`.
5. **Upload/validate test contacts** (**03 · Contacts**, optional).
   - Download **Template CSV**, fill `phone,name,role,consent,source`, and upload `.csv` (≤ 200 KB) or `.xlsx` (≤ 1 MB, max 500 rows).
   - Note: Contact lists and opt-out toggles here are **local preferences only** and are **not enforced** by the published n8n chatbot.
6. **Check read-only conversation sources** (**04 · Conversations**).
   - Shows WAHA chats only when `config.noweb.store` is enabled on the session, and n8n executions only when `N8N_API_KEY` is set in `.env`. Unavailable sources are clearly explained without modifying running containers.
7. **Review redacted traces** (**05 · Logs**).
   - Filter persistent entries stored in `runtime/activity.log.jsonl` (API keys, auth headers, lab tokens, and QR data are redacted).

---

## Fresh setup (new machine only)

Skip this section if your local `.env`, Docker volumes, and workflow already exist.

1. **Run `.\start.bat`** once to auto-generate `.env` with random local secrets (or pull images below if Docker images are not yet downloaded).
2. **Pull images & start containers for the first time** (only if `start.bat` reports missing images):
   ```powershell
   docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml up -d
   ```
3. **Import and configure n8n** at <http://localhost:5678>:
   - Create your local owner account.
   - Create a workflow → **Import from File** → select `ATW_Interactive_Menu.json`.
   - Node **01 - Incoming WhatsApp message**: keep POST, path `atw-interactive-menu`, Header Auth `X-ATW-N8N-Key` = `ATW_N8N_KEY` from `.env`.
   - Node **04 - Reply through WAHA**: Header Auth `X-Api-Key` = `WAHA_API_KEY` from `.env`.
   - Enable execution saving in workflow settings and **publish** the workflow.
4. **Run `.\start.bat`** to start the dashboard and link your test phone via QR.

---

## Available menu services

| Menu option | Service ID |
| --- | --- |
| Nearby jobs | `atw_nearby_jobs` |
| My balance | `atw_balance` |
| My earnings / payslip | `atw_earnings` |
| My applications | `atw_applications` |
| KYC status | `atw_kyc` |
| Request leave | `atw_leave` |
| Help / complaint | `atw_help` |
| Language | `atw_language` |

---

## Testing & manual commands

Run the automated dashboard test suite:

```powershell
py -3.12 -m unittest discover -s tests -v
```

Start only the dashboard (when Docker is already running):

```powershell
py -3.12 server.py
```

View live Docker logs:

```powershell
docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml logs -f --tail 50 waha n8n
```

Stop Docker services without deleting volumes or sessions:

```powershell
docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml stop
```

Verify the authenticated n8n webhook without sending a WhatsApp message:

```powershell
$key = ((Get-Content .env | Where-Object { $_ -match '^ATW_N8N_KEY=' }) -split '=',2)[1].Trim()
curl.exe -i -X POST "http://localhost:5678/webhook/atw-interactive-menu" -H "X-ATW-N8N-Key: $key" -H "Content-Type: application/json" -d "{}"
```

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `Could not create .env file` | Ensure PowerShell is available and the project folder is writable. Existing `.env` files are never overwritten. |
| `Docker Desktop is not running` | Open Docker Desktop, switch to Linux containers, wait until ready, then re-run `start.bat`. |
| `Session token mismatch` | Refresh the browser tab (`http://127.0.0.1:8765`) after restarting `server.py`. |
| `WAHA: Offline` | Check `docker compose -f compose.yaml -f compose.n8n.yaml -f compose.interactive.yaml ps` and port `3000`. |
| `QR code is not available` | If session status is already `WORKING`, no scan is needed. Otherwise click **Start session** first. |
| `WAHA chats: Unavailable` | Expected when `config.noweb.store.enabled` is off on the running `NOWEB` session. Leave the working session intact for demos. |
| `n8n executions: Not configured` | Optional: add `N8N_API_KEY=<key>` to `.env` and restart only `server.py`. Or view runs directly in n8n → **Executions**. |
| `Node 04 returns 401/403` | Confirm node 04's `X-Api-Key` credential in n8n matches `WAHA_API_KEY` in `.env`. |

---

## Scope and limitations

- Inbound-only demo using an unofficial linked-device WhatsApp integration (Meta Cloud API is recommended for production).
- Do not use for bulk messaging, OTP delivery, or real personal/financial data.
- Local contact lists and opt-out toggles inside `runtime/contacts.json` are **not** enforced by the live n8n workflow.
- Keep `.env`, `runtime/`, and Docker volumes (`n8n_data`, `waha_noweb_sessions`, `waha_sessions`) local and private. Never run `docker compose down -v` during routine cleanup.
