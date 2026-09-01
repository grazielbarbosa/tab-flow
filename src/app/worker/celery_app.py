from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "tabflow",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.worker.tasks"],
)
celery_app.conf.update(task_track_started=True, result_expires=3600)
