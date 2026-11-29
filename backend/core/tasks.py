from django.tasks import task


@task
def ping() -> str:
    """Round-trip check for the task queue."""
    return "pong"
