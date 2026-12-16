# SmartMeet

SmartMeet is a FastAPI appointment-management application with:

- A browser-based dashboard
- REST API and Swagger documentation
- SQLite for local development or PostgreSQL for Docker/production
- JWT login and API-key protection
- Conflict detection and idempotent appointment creation
- A multi-turn scheduling agent
- Optional local or remote MCP tool execution
- Audit and agent logs

The API, browser UI, agent, and MCP tools share the same appointment service and business rules.

## Prerequisites

### Local Windows setup

Install:

- Python 3.12
- Windows PowerShell
- A browser
- Optional: Docker Desktop for PostgreSQL or the Docker Compose stack

Verify Python:

```powershell
python --version
```

Use Python 3.12. The included virtual environment is at `.venv` and is currently configured for Windows.

## Local setup with SQLite

Run all commands from the SmartMeet project folder.



# Create the environment only if .venv does not already exist.
python -m venv .venv

# Allow scripts for this PowerShell session if activation is blocked.
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned

& .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Create or verify `.env`. The project currently uses this SQLite configuration for local development:

```dotenv
APP_NAME=SmartMeet
APP_ENV=development
API_HOST=127.0.0.1
API_PORT=8000
MCP_HOST=127.0.0.1
MCP_PORT=8001
DATABASE_URL=sqlite:///./smartmeet.db
POSTGRES_DB=smartmeet
POSTGRES_USER=smartmeet
POSTGRES_PASSWORD=<generate-a-random-password>
LOG_LEVEL=INFO

OPENAI_API_KEY=
OPENAI_BASE_URL=
OPENAI_MODEL=gpt-4o-mini

JWT_SECRET=<generate-a-random-secret-at-least-32-characters>
ACCESS_TOKEN_TTL_MINUTES=60
CORS_ORIGINS=["*"]

MCP_MODE=local
MCP_SERVER_URL=http://127.0.0.1:8001/sse
MCP_TIMEOUT_SECONDS=10
MCP_API_KEY=<generate-a-different-random-secret>
AGENT_USE_LLM=false
AGENT_LLM_TIMEOUT_SECONDS=15

MAX_DURATION_MINUTES=480
MAX_REQUEST_BYTES=1000000
RATE_LIMIT_REQUESTS=120
RATE_LIMIT_WINDOW_SECONDS=60
```

### Mandatory local values

These values must exist for normal local operation:

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | Yes | SQLite or PostgreSQL SQLAlchemy connection string |
| `JWT_SECRET` | Yes | Must be at least 32 characters for JWT signing |
| `MCP_MODE` | Yes | `local` or `remote` |
| `MCP_API_KEY` | Yes | Auth value used by MCP tools |
| `CORS_ORIGINS` | Yes | JSON-style list of allowed browser origins |

`OPENAI_API_KEY` is optional. When `AGENT_USE_LLM=false`, or when no valid OpenAI-compatible configuration exists, the agent uses deterministic rule-based parsing.

Generate `JWT_SECRET`, `MCP_API_KEY`, and `POSTGRES_PASSWORD` locally using:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep the generated values in `.env` or your hosting provider's secret settings; never put them in the dashboard, source code, or a committed file. The browser authenticates with a JWT obtained at login; it does not need a shared API key.

Do not copy the Docker `.env.example` PostgreSQL host directly into a local PowerShell run unless PostgreSQL is available at the hostname `db`. Use SQLite locally as shown above.

## Initialize and run locally

The application creates its SQLite tables during FastAPI startup. A separate Alembic migration is optional for SQLite local startup but required for the Docker PostgreSQL workflow.

Start the API and browser dashboard:

```powershell
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Keep this terminal open.

Open:

- Dashboard: http://127.0.0.1:8000/
- API documentation: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc
- Health status: http://127.0.0.1:8000/health

For a no-reload process:

```powershell
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Optional MCP server

The default `MCP_MODE=local` does not require the separate MCP server for local agent operations. Start the SSE MCP server when testing remote MCP transport or MCP clients:

```powershell
& .\.venv\Scripts\python.exe -m app.mcp.server
```

It listens on `http://127.0.0.1:8001/sse`.

To use remote mode, set:

```dotenv
MCP_MODE=remote
MCP_SERVER_URL=http://127.0.0.1:8001/sse
# Use the same secret-only MCP_API_KEY value configured for the MCP server.
```

Restart the API after changing agent or MCP values.

## First use in the browser

1. Open http://127.0.0.1:8000/.
2. Verify the status panel shows API online, database online, agent online, and MCP local.
3. Enter a name, email, and password of at least 8 characters.
4. Click **Register**; the dashboard signs in automatically.
5. To sign in later, enter the same email and password and click **Login**.
6. Create an appointment or use Agent chat.

Chat messages are presented as:

- **You**: messages sent by the browser user
- **SmartMeet AI**: responses generated by the agent

Agent scheduling is confirmation-based. After the agent identifies the title, date, time, and duration, it asks for confirmation. Reply with `yes` to execute or `no` to cancel.

A scheduling conflict means another appointment already overlaps at least one participant's time. The agent will report the conflict and ask for another date or time. It does not silently replace or move an existing appointment.

## Docker Compose setup

Docker Desktop must be running.

```powershell
cd C:\Users\yampa\Downloads\SmartMeet
Copy-Item .env.example .env
# Replace the placeholder JWT_SECRET, MCP_API_KEY, and POSTGRES_PASSWORD
# values in .env with separate randomly generated secrets.
docker compose up --build
```

Docker services:

| Service | URL or address | Purpose |
| --- | --- | --- |
| Agent/API/browser UI | http://localhost:8000 | FastAPI, dashboard, REST API |
| MCP SSE | http://localhost:8001/sse | MCP tools |
| PostgreSQL | localhost:5432 | Local-only database port |

Docker Compose uses:

- Database: `smartmeet`
- Database user: `smartmeet`
- Database password: the local `POSTGRES_PASSWORD` in `.env`
- PostgreSQL host inside Compose: `db`

Stop containers:

```powershell
docker compose down
```

Remove the persistent database volume:

```powershell
docker compose down -v
```

## Features

### Authentication and authorization

- User registration and login
- Bcrypt password storage
- JWT access tokens
- JWT authentication for protected API routes
- JWT authentication for protected API requests
- Access checks so users cannot modify or view another user's private conversation

### Appointment management

- Create appointments with title, optional description, date, time, timezone, and participants
- List appointments and inspect appointment details
- Reschedule appointments
- Cancel appointments
- Add and remove participants
- Prevent overlapping participant schedules
- Reject past times and invalid end-before-start ranges
- Apply a maximum appointment duration
- Support idempotency keys for repeated booking requests
- Use PostgreSQL advisory locks for concurrent conflict checks

### Agent chat

- Deterministic natural-language intent parsing
- Optional OpenAI-compatible LLM tool selection
- Multi-turn slot filling
- Confirmation before booking, cancelling, rescheduling, or removing participants
- Parsing for titles, dates, relative dates, 24-hour or 12-hour times, duration, and timezone
- Automatic conversation creation from the browser
- User and assistant messages persisted in the database
- Agent execution and audit logs

### MCP

- SSE MCP server
- API-key validation on every tool
- Shared appointment service with REST and agent operations
- Tools for booking, cancelling, rescheduling, participant management, lookup, listing, and availability

### Browser dashboard

- Live API, database, agent, and MCP status
- Registration and login controls
- Appointment booking and refresh controls
- Appointment cancellation, rescheduling, participant add/remove controls
- Agent chat with persisted conversation IDs
- Audit and agent log viewer
- Raw API response viewer
- Responsive dark UI

The dashboard is implemented with `app/static/index.html`, `app/static/styles.css`, and `app/static/app.js`. FastAPI serves these static files and therefore they are required to display the browser application. The REST API and `/docs` also remain usable without the browser UI.

## API authentication

Register and login endpoints are public. Protected API requests use:

```text
Authorization: Bearer <access_token>
```

Local development compatibility only (disabled outside development/test):

```text
X-User-Id: <existing_user_id>
```

Example registration:

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/auth/register `
  -ContentType 'application/json' `
  -Body '{"name":"Test User","email":"test@example.com","password":"Password123!"}'
```

## Main REST endpoints

- `POST /api/auth/register`
- `POST /api/auth/login`
- `POST /api/users`
- `GET /api/users`
- `POST /api/appointments`
- `GET /api/appointments`
- `GET /api/appointments/{id}`
- `PATCH /api/appointments/{id}`
- `DELETE /api/appointments/{id}`
- `POST /api/appointments/{id}/participants`
- `DELETE /api/appointments/{id}/participants/{user_id}`
- `POST /api/appointments/availability/check`
- `POST /api/conversations`
- `GET /api/conversations/{id}`
- `POST /api/conversations/{id}/messages`
- `GET /api/logs?limit=20`
- `GET /health`

Example booking:

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/appointments `
  -Headers @{"Authorization"="Bearer <access_token>"} `
  -ContentType 'application/json' `
  -Body '{"title":"Project review","date":"2030-01-01","start_time":"15:00","end_time":"16:00","timezone":"UTC","participant_ids":[]}'
```

## MCP tools

Remote and local agent execution expose:

- `book_appointment`
- `cancel_appointment`
- `reschedule_appointment`
- `add_participant`
- `remove_participant`
- `get_appointment`
- `list_appointments`
- `check_availability`

MCP calls require the server-side `MCP_API_KEY` and an `actor_user_id`. Booking also accepts `idempotency_key`. Do not expose the MCP key to browser code or public clients.

## Tests

Run all tests:

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
```

Run lint:

```powershell
& .\.venv\Scripts\python.exe -m ruff check .
```

The suite covers authentication, API behavior, authorization, conflicts, idempotency, SQL-injection-style input, request limits, logging, agent operations, MCP operations, and frontend serving.

## Live end-to-end validation

With the API running and `MCP_MODE=local`:

```powershell
& .\.venv\Scripts\python.exe scripts\e2e_check.py --skip-mcp
```

With the API and MCP server running:

```powershell
& .\.venv\Scripts\python.exe scripts\e2e_check.py
```

Optional alternate base URL:

```powershell
& .\.venv\Scripts\python.exe scripts\e2e_check.py --base-url http://127.0.0.1:8000 --skip-mcp
```

## Health and status meaning

`GET /health` reports:

- `status`: overall API status
- `database.status`: SQLite or PostgreSQL connectivity
- `agent.status`: agent runtime availability
- `mcp.status`: `local` or remote MCP connectivity

Example:

```json
{
  "status": "ok",
  "database": {"status": "online", "type": "sqlite"},
  "agent": {"status": "online", "mode": "local"},
  "mcp": {"status": "local", "mode": "local"}
}
```

## Troubleshooting

### `could not translate host name "db"`

The `.env` file is configured for Docker PostgreSQL while the API is running directly on Windows. Change `DATABASE_URL` to:

```dotenv
DATABASE_URL=sqlite:///./smartmeet.db
```

Then restart Uvicorn.

### Port 8000 is already in use

Stop the existing process or use another port:

```powershell
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010
```

Update browser and test URLs accordingly.

### Agent chat requests `/conversations/null/messages`

Create a conversation using **New conversation** or send your first chat message. The current browser automatically creates a conversation if no conversation ID is selected.

### JWT signing warning

Set `JWT_SECRET` to at least 32 characters. Restart the API after changing `.env`.

### MCP server not found

For local agent operation, keep:

```dotenv
MCP_MODE=local
```

For remote operation, start the MCP server and verify `MCP_SERVER_URL=http://127.0.0.1:8001/sse`.

### Appointment conflict

Use a non-overlapping date or time. The agent also accepts requests such as:

```text
Check availability tomorrow at 15:00 for 1 hour
```

## Public deployment checklist

Before internet deployment:

1. Set strong, unique `JWT_SECRET`, `MCP_API_KEY`, and database credentials in the hosting provider's secret settings.
2. Set `APP_ENV=production`.
3. Restrict `CORS_ORIGINS` to the real frontend origin.
4. Use managed PostgreSQL or a persistent database volume.
5. Terminate TLS at a reverse proxy or load balancer.
6. Run database migrations in the release process.
7. Verify `/health`, `/docs`, `/`, `/static`, and `/sse`.
8. Run the test suite and live end-to-end script against the deployed URLs.
