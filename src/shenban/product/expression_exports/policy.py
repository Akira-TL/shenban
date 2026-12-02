import os
from datetime import datetime, timedelta

from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin

MAX_SYNTHETIC_TTL_SECONDS = 86400


def synthetic_ttl_seconds() -> int:
    value = os.environ.get("SHENBAN_EXPRESSION_EXPORT_TEST_TTL_SECONDS", str(MAX_SYNTHETIC_TTL_SECONDS))
    if (
        not value.isascii()
        or not value.isdecimal()
        or len(value) > 5
        or not 1 <= int(value) <= MAX_SYNTHETIC_TTL_SECONDS
    ):
        raise ProductError(503, "EXPORT_POLICY_UNAVAILABLE", "本机合成资料的导出有效期配置无效。")
    return int(value)


def retention_deadline(origin: DataOrigin, created_at: datetime, consent_end: datetime | None = None) -> datetime:
    if origin != "synthetic":
        raise ProductError(503, "EXPORT_POLICY_UNAVAILABLE", "正式儿童资料的导出留存策略尚未获准。")
    technical_end = created_at + timedelta(seconds=synthetic_ttl_seconds())
    return min(technical_end, consent_end) if consent_end is not None else technical_end
