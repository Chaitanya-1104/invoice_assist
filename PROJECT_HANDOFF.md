# Invoice Guard - Project Handoff

This note captures the project goal, implementation history, current state, and
how to continue on a different computer. It is a handoff summary, not a copy of
the entire chat.

## Project goal and working style

Build a backend-centric vendor invoice anomaly guard for small businesses.
Owners upload supplier bills; the system verifies documents, extracts line
items, checks prices and invoice arithmetic, flags anomalies, and supports
human approval and payment scheduling.

The user wants to learn while building, in planned stages, with Django owning
the database and migrations. Keep explanations practical, say what each stage
does, and distinguish implemented/tested features from external integrations
that still need real credentials or setup.

## Current architecture

- **Django portal/API** owns users, vendors, catalog items, invoices, line items,
  anomaly alerts, approvals, and payment schedule records.
- **PostgreSQL** is the default database. SQLite is only an explicit
  `USE_SQLITE=1` local/test fallback.
- **MinIO/S3** stores uploaded invoice files.
- **RabbitMQ** carries durable events. The project can use a host RabbitMQ or
  the optional Compose broker.
- **Go ingestion service** consumes uploads, validates PDF/JPEG/PNG signatures
  and SHA-256 checksums, and emits verified/rejected events.
- **Python/Celery AI worker** consumes verified events, downloads files from
  MinIO, requests schema-constrained extraction from OpenAI, retries transient
  errors, and publishes extraction results.
- Django consumers persist results and run the audit rules; Django remains the
  sole application database writer.

The current audit implementation runs inside Django's extraction-result
consumer. A distinct audit microservice is not implemented.

## Completed functionality

1. Django authentication, vendor management, invoice upload, and dashboard.
2. PostgreSQL configuration, Compose PostgreSQL/MinIO infrastructure, and
   MinIO-backed document storage.
3. Persistent RabbitMQ event publishing and a Go ingestion worker with
   MIME/checksum validation and retry behavior.
4. Django event consumers for verification state and extraction results.
5. AI extraction worker using OpenAI structured output and configurable model
   (default `gpt-4o-mini`).
6. Django-owned invoice line items, catalog baselines, invoice-number duplicate
   checks, and anomaly checks for price increases, line/invoice math,
   unmatched items, and currency/baseline issues.
7. Human approval flow. Unresolved alerts block approval; approval records who
   approved and updates matching catalog price baselines.
8. Payment scheduling/cancellation records. These do not initiate real
   payments.
9. Authenticated, owner-scoped REST API for vendors, catalog, invoices, line
   items, alerts, and payment schedules; token and session authentication.
10. Multipart email/webhook intake endpoint protected by a configured shared
    secret. It accepts forwarded files but is not connected to an email
    provider.
11. Database readiness endpoint at `/health/`.
12. Root Docker image and Compose services for portal, database migrations,
    consumers, Go ingestion, and opt-in AI workers.
13. Documentation and tests for the above. Earlier fake `.pdf` fixtures were
    corrected; plain text test fixtures use `.txt`.

## Latest verification

The most recent run reported:

- Full Django suite: **33 tests passed**.
- AI extractor suite: **8 tests passed**.
- Go ingestion tests: passed.
- Django `check`: passed.
- Migration consistency (`makemigrations --check --dry-run`): passed.
- Compose configuration validation: passed.
- Root portal, Go ingestion, and AI worker images built successfully. The AI
  image was rebuilt after setting a non-root runtime user.

Not verified: a fresh, complete `docker compose up` stack and real invoice
processing through a live OpenAI API request. No live OpenAI request was made.
The new migration was generated but was not deliberately applied to the user's
production/existing database as part of this handoff.

## Migrations

Invoice migrations currently go through `invoices/migrations/0006_invoice_unique_vendor_invoice_file_hash.py`.
This adds a vendor-scoped unique constraint on a non-empty invoice file hash.
DRF token authentication also adds its standard `authtoken` migration.

Run migrations through Django; do not edit the database schema manually:

```bash
.venv/bin/python manage.py migrate
```

In Compose, the `migrate` service runs migrations before the portal starts.

## Start and test on a new computer

1. Clone/copy the repository and install Docker, Docker Compose, Python 3.12,
   and (for host-based Go work) Go.
2. Create a local environment file. Do not copy real credentials into source
   control:

   ```bash
   cp .env.example .env
   ```

3. Replace the sample `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD`, and
   `DJANGO_SECRET_KEY` values in `.env`. Set a real `OPENAI_API_KEY` only if
   testing AI extraction. Set a long random `INVOICE_INGESTION_WEBHOOK_SECRET`
   only if testing webhook intake.
4. For the full Compose stack:

   ```bash
   docker compose up --build -d
   docker compose exec portal python manage.py createsuperuser
   ```

   Visit `http://127.0.0.1:8000/`; check readiness at
   `http://127.0.0.1:8000/health/`.
5. AI extraction is opt-in and requires a valid OpenAI API key:

   ```bash
   docker compose --profile ai up --build -d
   ```

6. If using the existing host RabbitMQ, configure `DOCKER_RABBITMQ_URL` so
   containers can reach it. On Linux, the broker must listen on an address
   reachable from Docker; `host.docker.internal` may need host-gateway support.
   Alternatively, set
   `DOCKER_RABBITMQ_URL=amqp://guest:guest@rabbitmq:5672/%2F` and run:

   ```bash
   docker compose --profile broker up --build -d
   ```

   Keep the broker's default credentials for local testing only; configure
   proper credentials before exposing it beyond a trusted development setup.
7. Run tests after installing root dependencies:

   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   .venv/bin/python manage.py test
   ```

   AI worker tests can be run with:

   ```bash
   PYTHONPATH=services/ai-extractor \
     services/ai-extractor/.venv/bin/python -m unittest discover \
     -s services/ai-extractor/tests
   ```

   First create and install `services/ai-extractor/.venv` from
   `services/ai-extractor/requirements.txt` if it does not exist.

The default local setup instructions and API route list are also in
`README.md`. API endpoints use `/api/`; token authentication is available at
`/api/auth/token/`. The invoice intake webhook is `/api/intake/email/` and
expects multipart `vendor` and `file` fields plus the
`X-Invoice-Webhook-Secret` header.

## Important limitations and pending integration work

- No email provider is wired in; an external trusted system must forward
  messages/documents to the webhook.
- Payment scheduling is tracking only; no bank/payment provider is called.
- No live OpenAI extraction request has been exercised; a valid API key and
  bill image/PDF are needed for that test.
- Audit rules are in Django, not a separate deployable audit service.
- Compose configuration and images were validated, but the complete stack was
  not started and smoke-tested after the last changes.
- Production deployment still needs real secrets, TLS, broker/storage access
  controls, monitoring, backups, and deployment-specific configuration.
- Django is intentionally the only service that writes business records to
  PostgreSQL.

## Last known process state

The Django development server, Django invoice status consumer, and Go
ingestion worker that had been started in the prior working environment were
stopped and their processes verified exited. Docker containers were explicitly
left untouched. On a replacement laptop, check running containers/processes
before assuming any service is already running.

## Key files

- `README.md`: setup, event flow, REST API, and Compose usage.
- `docker-compose.yml`, `Dockerfile`, `.dockerignore`: application stack and
  container configuration.
- `config/settings.py`, `config/urls.py`, `config/health.py`: Django
  configuration, routes, and readiness check.
- `invoices/models.py`: invoice domain models.
- `invoices/api_views.py`, `invoices/api_serializers.py`,
  `invoices/api_urls.py`: REST API and webhook.
- `invoices/upload_service.py`: shared duplicate-aware upload and event
  publishing flow.
- `invoices/audit.py`, `invoices/approval.py`, `invoices/payments.py`:
  anomaly detection, approval, and payment scheduling logic.
- `invoices/status_consumer.py`, `invoices/extraction_consumer.py`: RabbitMQ
  consumers; Django persists business state.
- `services/ingestion-service/`: Go document verification service.
- `services/ai-extractor/`: Python/Celery extraction service.

This project handoff contains no API keys, passwords, or other local secrets.
