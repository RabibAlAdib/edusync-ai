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

Install Python 3.12, PostgreSQL with the pgvector extension, and Redis. Copy
`.env.example` to `.env` and fill in local connection details (never commit
`.env`), then install dependencies and start Django:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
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
detects Django from `manage.py`. `pyproject.toml` explicitly selects
`config.wsgi:application` so Vercel uses the production WSGI entrypoint rather
than the also-configured ASGI app. Import the repository into Vercel and
configure these environment variables for the Production environment:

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

Vercel installs the dependencies declared in `pyproject.toml` and runs
`collectstatic`; the same pinned runtime dependencies are listed in
`requirements.txt` for local installs. Vercel serves collected static files
from its CDN. Apply database migrations once against the production database
before serving traffic; do not run migrations at module import or on every
function start. `.vercelignore` excludes local datasets, uploads, and
credentials; configure integrations through Vercel environment variables
instead of committing credential files. Vercel's function filesystem is
ephemeral, so user uploads need an external object-storage backend. Celery
workers and beat must run on a separate worker service; Vercel serves the
Django web function.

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
