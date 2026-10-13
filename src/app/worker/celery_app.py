from celery import Celery
from celery.signals import worker_process_init

from app.core.config import settings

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
)


@worker_process_init.connect
def init_worker_database(**_: object) -> None:
    from app.core.database import Base, engine
    from app.models import Track  # noqa: F401

    Base.metadata.create_all(bind=engine)
