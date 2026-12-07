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

For local testing, set `DEMO_LOGIN_PASSWORD` in your ignored `.env` file to
the shared test-account password. The login page's **Login hints** disclosure
always shows the test usernames, but shows the password only in development
or when explicitly enabled for a Vercel Preview deployment with
`SHOW_DEMO_LOGIN_PASSWORDS=true` and `DEMO_LOGIN_PASSWORD` set. Production
deployments never render the demo password. These hints do not create accounts
or change existing passwords.

The course catalog import reads `Dataset/University_Dataset_FINAL - Course
Info.csv` by default and can be safely rerun; pass `--file PATH` to import a
different CSV with the same columns. After signing in, use **University
Course Catalog** in the sidebar (or visit `/catalog/`) to search and browse
all catalog records and their source fields.

The full dataset is also provided as individual CSV exports. To load every
sheet from those CSV files into Neon, pull the Production environment
variables locally first:

```powershell
vercel env pull .env.local --environment=production
```

`manage.py` loads `.env.local` before choosing the settings module. Confirm
that it contains `DJANGO_SETTINGS_MODULE=config.settings.prod`,
`DJANGO_SECRET_KEY`, and `POSTGRES_DB_URL`. Then validate the dataset, apply
the existing schema migrations, and import:

```powershell
python manage.py import_university_workbook --csv-dir Dataset --dry-run
python manage.py migrate
python manage.py import_university_workbook --csv-dir Dataset
```

The CSV importer checks every sheet's columns and relationships, and verifies
that the two Course Info CSV exports are identical before importing that sheet
once. It updates existing workbook records and creates missing student and
faculty accounts. Set `UNIVERSITY_DATASET_INITIAL_PASSWORD` securely in the
environment before importing if new accounts need to be created; existing
account passwords are not changed. Every newly created account receives this
same initial password, so use a shared password only for demo data and rotate
it before real users access the site. `migrate` applies existing database
schema migrations; importing CSV records does not require creating a new migration.
`.env.local` is gitignored. Do not add the private source datasets to Git or
the Vercel bundle.

The admin dashboard links to editable tables for each sheet. Student and
faculty accounts created by the importer use their dataset IDs as usernames,
and their dashboards fetch the matching university profile and related
records from the database. Faculty can review assigned courses, sections,
student rosters, and imported routine schedules from the Faculty dashboard
and Courses/Schedule pages. Faculty can submit dated room requests and exam
constraints for their assigned courses. Students can message a faculty
member from **Contact Faculty**; only that faculty member can view the thread,
and replies appear in the student's messages with an in-app notification.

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
  comma-separated (a JSON list is also accepted). Vercel's deployment,
  branch, and production hostnames are added automatically from its
  `VERCEL_URL`, `VERCEL_BRANCH_URL`, and `VERCEL_PROJECT_PRODUCTION_URL`
  environment variables.
- `REDIS_URL` — a reachable Redis service, required by the configured cache
  and task broker
- `CSRF_TRUSTED_ORIGINS` — custom-domain origins as `https://...`,
  comma-separated; Vercel deployment, branch, and production origins are
  added automatically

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
