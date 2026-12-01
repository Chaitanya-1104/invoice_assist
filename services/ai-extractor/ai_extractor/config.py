import os


RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:5672/%2F")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
MINIO_ENDPOINT_URL = os.getenv("MINIO_ENDPOINT_URL", "http://127.0.0.1:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ROOT_USER", "invoice_guard")
MINIO_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "invoice_guard_minio")
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "invoice-files")
AI_MAX_FILE_BYTES = int(os.getenv("AI_MAX_FILE_BYTES", str(20 * 1024 * 1024)))
TASK_QUEUE = "invoice.extract.tasks"
EVENT_EXCHANGE = "invoice.events"
EXTRACTION_QUEUE = "invoice.extraction"
EXTRACTION_RESULTS_QUEUE = "invoice.extraction-results"
STATUS_QUEUE = "invoice.portal-status"
