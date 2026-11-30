from django.http import HttpRequest
from ninja import Router, Schema

router = Router(tags=["system"])


class Health(Schema):
    status: str


@router.get("/health", response=Health, auth=None)
def health(request: HttpRequest) -> dict[str, str]:
    return {"status": "ok"}
