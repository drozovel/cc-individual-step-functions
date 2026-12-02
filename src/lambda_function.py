"""ind-validate-capsule: проверяет заявку на «капсулу времени».

Вызывается из машины состояний ind-capsule-workflow (AWS Step Functions).
При неверных данных выбрасывает ValidationError — Step Functions
перехватывает эту ошибку по имени в блоке Catch.
"""
import uuid
from datetime import datetime, timezone

MAX_TITLE = 100
MAX_MESSAGE = 1000
MIN_WAIT, MAX_WAIT = 10, 300  # секунды; в учебном сценарии ждём недолго


class ValidationError(Exception):
    """Имя класса становится именем ошибки в Step Functions."""


def lambda_handler(event, context):
    title = str(event.get("title", "")).strip()
    message = str(event.get("message", "")).strip()
    open_in = event.get("openInSeconds")

    errors = []
    if not title:
        errors.append("title пустой")
    elif len(title) > MAX_TITLE:
        errors.append(f"title длиннее {MAX_TITLE} символов")
    if not message:
        errors.append("message пустой")
    elif len(message) > MAX_MESSAGE:
        errors.append(f"message длиннее {MAX_MESSAGE} символов")
    if not isinstance(open_in, int) or isinstance(open_in, bool):
        errors.append("openInSeconds должен быть целым числом")
    elif not MIN_WAIT <= open_in <= MAX_WAIT:
        errors.append(f"openInSeconds должен быть от {MIN_WAIT} до {MAX_WAIT}")

    if errors:
        raise ValidationError("; ".join(errors))

    return {
        "capsuleId": str(uuid.uuid4()),
        "title": title,
        "message": message,
        "openInSeconds": open_in,
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
