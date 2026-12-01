# Invoice Guard

Invoice Guard is a staged learning project for detecting duplicate invoices and anomalous supplier prices.

## Backend capabilities

- Django authentication and owner-scoped vendor, catalog, invoice, line-item, alert, and payment-schedule APIs
- PostgreSQL as the application database; Django owns all database migrations and writes
- MinIO/S3 document storage and durable RabbitMQ events
- Go ingestion worker for document type and checksum verification
- Python/Celery extraction worker with structured OpenAI output and retries
- Django audit rules for price changes, invoice math, duplicate supplier invoice numbers, and unmatched items
- Human approval, catalog baseline updates, and payment scheduling records

Payment scheduling records an intended payment date only. No payment is sent to a bank or payment provider.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
docker compose up -d postgres minio
set -a && . ./.env && set +a
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

Open `http://127.0.0.1:8000/`.

The local-development command starts only the PostgreSQL and MinIO dependencies, leaving Django running on the host. PostgreSQL is published on port `5434` so it can coexist with another local PostgreSQL instance; MinIO's API and console are on ports `9000` and `9001`. By default, the host app uses RabbitMQ on `127.0.0.1:5672`. To use the optional Compose broker instead, run `docker compose --profile broker up -d postgres minio rabbitmq` and set `RABBITMQ_URL=amqp://guest:guest@127.0.0.1:5673/%2F` in `.env`.

Compose initializes the configured bucket on first startup. The MinIO Console is at `http://127.0.0.1:9001`; use the credentials from `.env`. The sample credentials are for local development only.

The Django process uses PostgreSQL and MinIO when the `.env` settings are loaded. SQLite is retained only as an explicit test/local fallback (`USE_SQLITE=1`). The sample credentials are for local development only.

## Run the complete local stack with Compose

Copy `.env.example` to `.env`, replace the sample passwords and Django secret key, then start the application stack:

```bash
docker compose up --build -d
```

This starts PostgreSQL, MinIO, the Django portal/API, Go ingestion, and Django's status and extraction-result consumers. Migrations and static assets are prepared before the portal starts. The host RabbitMQ must be reachable from Docker at `DOCKER_RABBITMQ_URL`; on Linux, the host broker must listen on an address reachable from the Docker bridge. Alternatively, set `DOCKER_RABBITMQ_URL=amqp://guest:guest@rabbitmq:5672/%2F` in `.env` and run `docker compose --profile broker up --build -d`.

The AI listener and Celery worker are opt-in because they require an OpenAI API key:

```bash
# Set OPENAI_API_KEY in .env first.
docker compose --profile ai up --build -d
```

Open the portal at `http://127.0.0.1:8000/`. Check portal/database readiness at `http://127.0.0.1:8000/health/`. Follow worker output with `docker compose logs -f go-ingestion invoice-status-consumer invoice-extraction-consumer`; include `ai-extractor-listener ai-extractor-worker` when using the `ai` profile.

Create the first admin user with `.venv/bin/python manage.py createsuperuser` for the host setup, or `docker compose exec portal python manage.py createsuperuser` for the Compose setup.

## Run tests

```bash
.venv/bin/python manage.py test
```

The tests use PostgreSQL by default. To run with the Compose database, source the local `.env` before running them.

## REST API

The API is under `/api/` and requires an authenticated session or token. Create a Django user in Admin or with `createsuperuser`, then obtain a token:

```bash
curl -X POST http://127.0.0.1:8000/api/auth/token/ \
  -d 'username=YOUR_USERNAME&password=YOUR_PASSWORD'
```

Send the returned token as `Authorization: Token YOUR_TOKEN`. Main routes include:

- `GET, POST /api/vendors/`
- `GET, POST /api/catalog-items/`
- `GET /api/invoices/`, `POST /api/invoices/upload/`
- `POST /api/invoices/{id}/approve/`
- `GET /api/invoice-line-items/`, `GET /api/anomaly-alerts/`
- `POST /api/anomaly-alerts/{id}/resolve/`
- `GET /api/payment-schedules/`, `POST /api/payment-schedules/schedule/`
- `POST /api/payment-schedules/{id}/cancel/`

Invoice uploads use multipart fields `vendor` (the vendor ID) and `file`. Querysets are scoped to the signed-in user's vendors; staff users can access all records.

### Email/webhook intake

Set a long random `INVOICE_INGESTION_WEBHOOK_SECRET` in `.env` before enabling intake. The endpoint is disabled with `503` while the secret is unset. A trusted email/webhook integration can submit multipart `vendor` (vendor ID) and `file` fields to `POST /api/intake/email/` with the `X-Invoice-Webhook-Secret` header. Protect this endpoint with HTTPS and keep the secret private. This endpoint accepts documents into the same queue; connecting to an actual email provider remains a deployment-specific integration.

## Invoice event flow

The upload view publishes a persistent `invoice.uploaded` event to the durable `invoice.events` exchange. The Go ingestion service consumes it, reads the object from MinIO, checks its SHA-256 checksum, and accepts only PDF, JPEG, or PNG content.

Run the Go worker on the host in one terminal:

```bash
set -a && . ./.env && set +a
cd services/ingestion-service
go run ./cmd/worker
```

In another terminal, start Django's status consumer:

```bash
set -a && . ./.env && set +a
.venv/bin/python manage.py run_invoice_status_consumer
```

Upload an invoice from the dashboard. Valid files produce `invoice.verified`; unsupported or tampered files produce `invoice.rejected`. Django consumes these results and updates the database, keeping Django as the sole owner of invoice records. Verified events are consumed by the Python AI extraction service through the durable `invoice.extraction` queue. The service downloads the document from MinIO, asks OpenAI `gpt-4o-mini` for schema-constrained line items, and publishes `invoice.extracted`. Django consumes that result and stores the line items and invoice total; Django remains the sole database writer. Transient provider and storage failures are retried with exponential backoff, while exhausted extraction tasks publish `invoice.extraction_failed`.

The Django extraction-result consumer then runs the first audit rules: compare matched items with each vendor's approved catalog price and configured threshold, check line and invoice totals, and detect repeated invoice numbers for the same vendor. Add catalog baselines in Django Admin before uploading invoices. Matching uses normalized item descriptions and requires matching invoice/catalog currencies; unknown items or unavailable currency baselines are flagged for review. Invoices with findings become `FLAGGED`; clean invoices remain `EXTRACTED` for a person to approve. Resolve any alerts and use the Django Admin **Approve selected invoices** action. Approval is blocked while alerts remain unresolved, records the approver and timestamp, and updates catalog last-approved and average prices from currency-matched line items. The audit logic is modular in Django for now; deploying it as a separate audit service is still pending.

Before starting the AI service, set `OPENAI_API_KEY` in your local `.env`; do not commit a real key. Install and start the event listener and Celery worker in separate terminals:

```bash
set -a && . ./.env && set +a
python3 -m venv services/ai-extractor/.venv
services/ai-extractor/.venv/bin/pip install -r services/ai-extractor/requirements.txt
PYTHONPATH=services/ai-extractor services/ai-extractor/.venv/bin/python -m ai_extractor.listener
```

In another terminal:

```bash
set -a && . ./.env && set +a
PYTHONPATH=services/ai-extractor services/ai-extractor/.venv/bin/celery -A ai_extractor.celery_app:app worker -Q invoice.extract.tasks --loglevel=INFO
```

In another terminal, run Django's extraction-result consumer:

```bash
set -a && . ./.env && set +a
.venv/bin/python manage.py run_invoice_extraction_consumer
```

The AI worker uses the same MinIO and RabbitMQ settings as the portal. Its accepted file size is configurable with `AI_MAX_FILE_BYTES` (default 20 MiB). Build its container with `docker build -t invoice-guard-ai-extractor:local services/ai-extractor`; the listener and Celery worker are separate processes and should be run as separate containers in deployment.

The broker URL and MinIO settings are configurable through the environment. The sample broker URL points to RabbitMQ on `127.0.0.1:5672`; use the correct credentials for your local broker.

The Go ingestion, Django consumers, and optional AI services can run as Compose services or as host processes as described above.

## Current model ownership

Django owns the Vendor, CatalogItem, Invoice, InvoiceLineItem, and AnomalyAlert records. Invoice files use MinIO when `USE_MINIO=1`; local Django file storage remains available when MinIO is disabled.

## Next milestone

The audit rules currently run in Django's extraction-result consumer rather than a separate audit microservice. Production email-provider integration, payment-provider execution, deployment secrets, TLS, and operational monitoring still need environment-specific setup.
