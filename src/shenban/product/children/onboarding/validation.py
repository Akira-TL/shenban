from datetime import datetime
from zoneinfo import ZoneInfo

from shenban.product.avatars.catalog import is_builtin
from shenban.product.children.models import ChildProfile, ProfileRules
from shenban.product.errors import FieldError, ProductError


def validate_profile(
    profile: ChildProfile, rules: ProfileRules, now: datetime, *, allow_uploaded_avatar: bool = False
) -> None:
    errors: list[FieldError] = []
    if not 1 <= len(profile.nickname) <= rules.nickname_limit:
        errors.append(
            FieldError(field="nickname", code="LENGTH_INVALID", message=f"昵称须为1至{rules.nickname_limit}个字符")
        )
    age = profile.age_years
    if profile.birth_date is not None:
        today = now.astimezone(ZoneInfo(rules.timezone)).date()
        if profile.birth_date > today:
            errors.append(FieldError(field="birthDate", code="DATE_INVALID", message="出生日期不能晚于今天"))
        computed = (
            today.year
            - profile.birth_date.year
            - ((today.month, today.day) < (profile.birth_date.month, profile.birth_date.day))
        )
        if age is not None and age != computed:
            errors.append(FieldError(field="ageYears", code="AGE_MISMATCH", message="年龄与出生日期不一致"))
        age = computed
    if age is None:
        errors.append(FieldError(field="ageYears", code="AGE_REQUIRED", message="请填写出生日期或年龄"))
    elif not rules.min_age <= age <= rules.max_age:
        errors.append(
            FieldError(
                field="ageYears", code="AGE_INVALID", message=f"当前资料范围为{rules.min_age}至{rules.max_age}周岁"
            )
        )
    if profile.avatar_asset_id is not None and not allow_uploaded_avatar and not is_builtin(profile.avatar_asset_id):
        errors.append(
            FieldError(
                field="avatarAssetId", code="ASSET_INVALID", message="请选择目录中的虚拟头像，照片须在同意后上传并关联"
            )
        )
    if errors:
        raise ProductError(422, "VALIDATION_FAILED", "请检查儿童档案中的填写内容", tuple(errors))
