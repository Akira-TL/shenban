from datetime import date, datetime
from zoneinfo import ZoneInfo


def age_in_timezone(birth: date, now: datetime, timezone: str) -> int:
    today = now.astimezone(ZoneInfo(timezone)).date()
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
