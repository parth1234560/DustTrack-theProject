# DustTrack backend

The main API: sign-in, roles, roads, photo uploads, inspections, reviews, priority scores and dashboard numbers.

Built with FastAPI. It stores records in PostgreSQL and photos on shared storage, and calls the [AI service](../ai-service) in the background.

```mermaid
flowchart LR
  req([Request]) --> r[routes/<br/>API addresses] --> s[services/<br/>business logic] --> p[repositories/<br/>SQL] --> db[(PostgreSQL)]
  s --> fs[(Photos)]
  s --> ai[AI service]
```

Routes stay thin, the rules live in `services/`, and all application SQL lives in `repositories/`. The one exception is `dbsetup.py`, which prepares the database.

## What each file does

All files are in [`dusttrack_backend/`](dusttrack_backend). The `__init__.py` files only mark packages; the top one also holds the version number.

### Start-up

| File | Job |
| --- | --- |
| [`main.py`](dusttrack_backend/main.py) | Creates the app, connects the routes, logs requests, and every minute marks stuck inspections as `FAILED` |
| [`dbsetup.py`](dusttrack_backend/dbsetup.py) | Runs as a separate job before a release: creates the database user, database and tables, and can import old SQLite data once |

### `core/`: shared foundations

| File | Job |
| --- | --- |
| [`config.py`](dusttrack_backend/core/config.py) | Reads all settings from environment variables |
| [`container.py`](dusttrack_backend/core/container.py) | Builds the database, storage, sign-in and AI client objects once and connects them |
| [`deps.py`](dusttrack_backend/core/deps.py) | Finds the signed-in user and checks their role before a route runs |
| [`errors.py`](dusttrack_backend/core/errors.py) | Gives every error the same JSON shape |
| [`logging.py`](dusttrack_backend/core/logging.py) | Writes logs as one JSON line each |
| [`security.py`](dusttrack_backend/core/security.py) | Allows 30 seconds of clock difference when checking tokens |

### `routes/`: API addresses

| File | Job |
| --- | --- |
| [`system.py`](dusttrack_backend/routes/system.py) | Health check, sign-in and "who am I" |
| [`segments.py`](dusttrack_backend/routes/segments.py) | List, read and add roads |
| [`inspections.py`](dusttrack_backend/routes/inspections.py) | Upload a photo; submit, list, retry and review inspections; dashboard numbers |

### `services/`: business logic

| File | Job |
| --- | --- |
| [`inspection_service.py`](dusttrack_backend/services/inspection_service.py) | The heart of the backend: the full life of an inspection, from upload to result |
| [`ai_client.py`](dusttrack_backend/services/ai_client.py) | Calls the AI service and turns its failures into clear errors |
| [`priority.py`](dusttrack_backend/services/priority.py) | Calculates the 0–100 score with a fixed rule, not AI |
| [`cognito_auth.py`](dusttrack_backend/services/cognito_auth.py) | Signs users in with Amazon Cognito and verifies their token on each request |
| [`image_validation.py`](dusttrack_backend/services/image_validation.py) | Checks that an upload really is a safe JPEG, PNG or WebP |
| [`storage.py`](dusttrack_backend/services/storage.py) | Saves and reads photos on disk (Amazon EFS on AWS) |
| [`dashboard_service.py`](dusttrack_backend/services/dashboard_service.py) | Calculates the supervisor's totals and top-priority roads |
| [`presenters.py`](dusttrack_backend/services/presenters.py) | Turns internal records into API responses |

### `repositories/`: database access

| File | Job |
| --- | --- |
| [`base.py`](dusttrack_backend/repositories/base.py) | Lists the operations that any database must offer |
| [`postgres.py`](dusttrack_backend/repositories/postgres.py) | Implements them for PostgreSQL; also holds the table definitions and connection pool |
| [`seed.py`](dusttrack_backend/repositories/seed.py) | Adds 8 demo roads when there are none |

### `models/` and `schemas/`: data shapes

| File | Job |
| --- | --- |
| [`models/domain.py`](dusttrack_backend/models/domain.py) | Internal records: user, road, upload, inspection, review |
| [`schemas/api.py`](dusttrack_backend/schemas/api.py) | What the API accepts and returns |
| [`schemas/ai.py`](dusttrack_backend/schemas/ai.py) | What the AI service must return; checked again here |

## What happens to one inspection

1. The inspector asks for an upload slot, then sends the photo. `image_validation.py` checks it and `storage.py` saves it.
2. The inspector submits. The record is saved as `PENDING` and the API replies **202** at once.
3. In the background it becomes `PROCESSING`, and `ai_client.py` calls the AI service.
4. A valid answer makes it `COMPLETED`. Any error makes it `FAILED`, and the user can retry.
5. `priority.py` calculates the score each time the record is read, so the waiting time is always current.
6. A supervisor can confirm or change the severity. Their decision replaces the AI's in the score.

## Main settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | local values, empty password | PostgreSQL connection |
| `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID` | required | Sign-in |
| `AI_SERVICE_URL` | `http://ai-service:8001` | Address of the AI service |
| `AI_SERVICE_TIMEOUT_SECONDS` | 60 | 300 on EKS; must be longer than the AI service's own limit |
| `INTERNAL_API_TOKEN` | not set | Shared secret sent to the AI service |
| `UPLOAD_DIR` | `/data/uploads` | Folder for photos |
| `STALE_PROCESSING_MINUTES` | 5 | When a stuck inspection is marked `FAILED` |

While the backend runs, interactive API docs are at `/api/docs`.

## Good to know

- **Several pods can run safely.** Status changes are atomic in PostgreSQL, so two pods cannot process the same inspection.
- **AI work is not in a queue.** It runs inside the backend pod. If that pod stops, the inspection is later marked `FAILED` and must be retried.
- **The AI being down does not make the backend unhealthy.** Sign-in, roads, history and the dashboard keep working.
