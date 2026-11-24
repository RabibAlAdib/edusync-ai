# EduSync AI

A single Django application for university course support, built around two
modules:

1. **AI Teaching Assistant chatbot** — Admin / Faculty / Student roles.
   Faculty connect one Google Drive folder per course; the chatbot answers
   only from faculty-approved material, with citations, and falls back to
   "Ask faculty" when material doesn't cover a question.
2. **Routine & Exam Conflict Resolver** — a constraint solver (Google
   OR-Tools CP-SAT) schedules exams and routines across 3 buildings
   (Jubilee, DMK, BC), 9 floors, 150+ rooms, while the language model only
   parses constraints and explains conflicts.

Full requirements live in the project's SRS, Module Specs, and Development
Implementation Plan documents.

## Stack

Single-framework, single-deployable-unit by design — see `Custom
Instruction.md` for the full rationale.

| Layer | Choice |
|---|---|
| Web framework | Django 5.2 (templates + HTMX) |
| JSON endpoints | Django REST Framework (only where genuinely needed) |
| Streaming | Server-Sent Events via `StreamingHttpResponse` |
| Database | PostgreSQL 16 + pgvector |
| Background jobs | Celery + Redis |
| Scheduling solver | Google OR-Tools CP-SAT |
| Ingestion | Google Drive service account |
| Auth | Django session auth + CSRF (no JWT) |

## Project layout

```
config/            Django project (settings package: base/dev/prod)
accounts/          Users, roles (Admin/Faculty/Student), auth
courses/           Courses, sections, enrollment
llm/               LLM provider abstraction (OpenAI / Gemini swap)
ingestion/         Google Drive sync, document extraction, embeddings
chat/              Chatbot conversations, citations, "Ask faculty" fallback
evaluation/        Homework/exam image evaluation (faculty-approved estimates)
analytics/         Topic-level chat analytics, student progress dashboards
scheduler/         Routine & Exam Conflict Resolver (OR-Tools CP-SAT)
notifications/     Email/in-app notifications
portal/            Shared templates, navigation, dashboards per role
```

Apps are listed above in FK-dependency order — later apps may depend on
earlier ones, never the reverse.

## Local development

1. Copy `.env.example` to `.env` and fill in real values (never commit `.env`).
2. Build and start everything:
   ```bash
   docker compose up --build
   ```
   This starts PostgreSQL (with pgvector), Redis, the Django dev server
   (`:8000`), a Celery worker, and Celery beat.
3. Run migrations (once models exist) and create an admin user:
   ```bash
   docker compose exec app python manage.py migrate
   docker compose exec app python manage.py createsuperuser
   ```

### Without Docker

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# requires a local PostgreSQL (with pgvector) and Redis instance;
# point POSTGRES_HOST / REDIS_URL in .env at them. On Debian/Ubuntu, the
# pgvector extension itself is a separate OS package matching your
# installed postgresql version, e.g.:
#   sudo apt-get install postgresql-16-pgvector
# (the docker-compose.yml path above doesn't need this — the
# pgvector/pgvector:pg16 image already bakes the extension in.)
python manage.py migrate
python manage.py import_university_course_dataset
python manage.py runserver
```

The course catalog import reads `Dataset/University_Dataset_FINAL - Course
Info.csv` by default and can be safely rerun; pass `--file PATH` to import a
different CSV with the same columns. After signing in, use **University
Course Catalog** in the sidebar (or visit `/catalog/`) to search and browse
all catalog records and their source fields.

The multi-sheet university workbook can be imported with
`python manage.py import_university_workbook --dry-run` to validate it first,
then `python manage.py import_university_workbook` to load its sheets into
separate database tables. Set `UNIVERSITY_DATASET_INITIAL_PASSWORD` in the
local environment before importing if student or faculty accounts still need
to be created. The admin dashboard links to editable tables for each sheet;
student and faculty dashboards show their linked workbook records.

## Deploying to Vercel

The project targets Python 3.12 (`.python-version`) and Vercel's Python runtime
detects the Django entry point from `manage.py` and `config/wsgi.py`. Import the
repository into Vercel and configure these environment variables for the
Production environment:

- `DJANGO_SETTINGS_MODULE=config.settings.prod`
- `DJANGO_SECRET_KEY` — a newly generated production key
- `POSTGRES_DB_URL` — the PostgreSQL/Neon connection URL
- `DJANGO_ALLOWED_HOSTS` — your Vercel hostname and any custom domains,
  comma-separated
- `REDIS_URL` — a reachable Redis service, required by the configured cache
  and task broker
- `CSRF_TRUSTED_ORIGINS` — custom-domain origins as `https://...`,
  comma-separated; the current Vercel deployment hostname is added
  automatically

Vercel collects and serves Django static files from `STATIC_ROOT`. Apply
database migrations once against the production database before serving
traffic; do not run migrations at module import or on every function start.
The deployment excludes the local workbook and service-account JSON file.
Configure integrations through Vercel environment variables instead of
committing credential files. Vercel's function filesystem is ephemeral, so
user uploads need an external object-storage backend. Celery workers and beat
must run on a separate worker service; Vercel serves the Django web function.

## Settings

`DJANGO_SETTINGS_MODULE` selects the environment:

- `config.settings.dev` — local development (default for `manage.py`).
- `config.settings.prod` — production (default for `wsgi.py` / `asgi.py`;
  requires `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS` to be set).

Both import shared settings from `config.settings.base`.

## Status

See `claude/EduSync AI Development Progress Tracker.md` in the project
workspace for week-by-week status against the Development Implementation
Plan. Phase 1 (Weeks 1–2) is complete: custom User + roles, auth, base
template, role dashboards, CI.
