from celery import Celery

from .config import RABBITMQ_URL, TASK_QUEUE

app = Celery("ai_extractor", broker=RABBITMQ_URL)
app.conf.update(
    accept_content=["json"],
    task_default_queue=TASK_QUEUE,
    task_default_delivery_mode="persistent",
    task_ignore_result=True,
    task_serializer="json",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"confirm_publish": True},
)
app.autodiscover_tasks(["ai_extractor"])
