from celery import Celery
from celery.signals import worker_process_init

from app.core.config import settings
from app.core.observability import configure_logging, get_logger

celery_app = Celery(
    "tabflow",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.worker.tasks"],
)
celery_app.conf.update(
    broker_connection_retry_on_startup=True,
    task_track_started=True,
    result_expires=3600,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    # O Celery não deve reconfigurar os loggers: o formato é o JSON do
    # tabflow (issue #26), configurado abaixo e no worker_process_init.
    worker_hijack_root_logger=False,
)

configure_logging()
logger = get_logger("worker")


@worker_process_init.connect
def init_worker_database(**_: object) -> None:
    from app.core.database import ensure_schema
    from app.models import Track  # noqa: F401

    # Processo filho do pool: reconfigura o logging JSON nele também.
    configure_logging()
    ensure_schema()
    logger.info("worker pronto")
