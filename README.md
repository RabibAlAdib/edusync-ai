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
# point POSTGRES_HOST / REDIS_URL in .env at them.
python manage.py migrate
python manage.py runserver
```

## Settings

`DJANGO_SETTINGS_MODULE` selects the environment:

- `config.settings.dev` — local development (default for `manage.py`).
- `config.settings.prod` — production (default for `wsgi.py` / `asgi.py`;
  requires `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS` to be set).

Both import shared settings from `config.settings.base`.

## Status

Project scaffold only — Django project, 10 apps, settings split, Docker
Compose for local dev, and dependency pins. No models, views, or business
logic yet; those land app by app in the development plan's weekly tiers
(Core / Extended / Stretch).
