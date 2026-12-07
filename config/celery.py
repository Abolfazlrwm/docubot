"""Celery application. Configuration lives in Django settings under the CELERY_ namespace."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("config")

app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


def _connect_request_id_signals() -> None:
    from celery.signals import before_task_publish, task_postrun, task_prerun

    from apps.common import request_id

    before_task_publish.connect(request_id.attach_request_id_to_task, weak=False)
    task_prerun.connect(request_id.bind_request_id_for_task, weak=False)
    task_postrun.connect(request_id.clear_request_id_after_task, weak=False)


_connect_request_id_signals()
