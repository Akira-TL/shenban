import argparse
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid5

from ops import DEFAULT_RUN, ROOT, DemoAccess, private_path
from pydantic import Field, StrictInt, StringConstraints, TypeAdapter, ValidationError

from shenban.product.assessment_scales.models import (
    AssessmentType,
    FrozenScaleModel,
    ScaleApproval,
    ScaleLicense,
    ScaleManifest,
    ScaleOption,
    ScaleQuestion,
    ScaleSnapshot,
)
from shenban.product.assessment_scales.publisher import LocalAssessmentScalePublisher
from shenban.product.contents.importer import MANIFEST_LIMIT
from shenban.product.contents.models import AgeRange, Instant, Label, Text
from shenban.product.contents.storage import read_file
from shenban.product.database import ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.recovery.lease import store_lease
from shenban.product.recovery.ledger import RecoveryError, require_synthetic_store

SOURCE = ROOT / "docs/content/demo/v1/assessments/questions.json"
ASSESSMENTS: frozenset[AssessmentType] = frozenset(("articulation", "expression_social", "reassessment"))
AUTHORIZATION = "用户授权为 dec04-showcase 准备原创非临床题，范围限当前私有合成演示库。"
QuestionKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,49}$")]


class QuestionDraft(FrozenScaleModel):
    key: QuestionKey
    prompt: Text
    target: Text | None = None


class ObservationSet(FrozenScaleModel):
    type: AssessmentType
    title: Label
    questions: Annotated[tuple[QuestionDraft, ...], Field(min_length=1)]


class AuthoredObservations(FrozenScaleModel):
    version: Annotated[StrictInt, Field(ge=1)]
    sets: Annotated[tuple[ObservationSet, ...], Field(min_length=3, max_length=3)]


class Arguments(argparse.Namespace):
    run: str
    synthetic_only: bool
    confirm_engineering_review: bool
    reviewed_by: UUID
    reviewed_at: datetime
    expires_at: datetime


def identity(run: str, label: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"urn:shenban:{run}:engineering-assessment:{label}")


def private_store(run: str) -> ProductSettings:
    if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", run) is None:
        raise ValueError("实例名须以小写字母开头，最多 32 位，仅允许小写字母、数字和连字符。")
    instance = ROOT / "outputs/family-demo" / run
    database = instance / "product.sqlite3"
    private_path(instance, directory=True)
    private_path(database)
    return ProductSettings(database_path=database, allow_synthetic_data=True)


def verify_store(settings: ProductSettings, args: Arguments) -> None:
    prepared = None
    if args.run != DEFAULT_RUN:
        instance = settings.database_path.parent
        private_path(instance / "private", directory=True)
        marker = instance / "access.json"
        private_path(marker)
        prepared = DemoAccess.model_validate_json(read_file(marker, MANIFEST_LIMIT))
        if args.expires_at > prepared.role_expires_at:
            raise ValueError("演示观察题的许可截止时间不得晚于实例的角色有效期")
    address = settings.database_path.as_uri()
    with closing(sqlite3.connect(f"{address}?mode=ro", uri=True)) as connection:
        connection.execute("BEGIN")
        require_synthetic_store(connection)
        if (
            prepared is not None
            and not connection.execute(
                "SELECT 1 FROM product_organizations WHERE org_id=? AND data_origin='synthetic' AND status='active'",
                (str(prepared.organization_id),),
            ).fetchone()
        ):
            raise ValueError("演示清单与合成资料库不一致")
        child = connection.execute(
            "SELECT 1 FROM product_children WHERE data_origin='synthetic' AND status='active' LIMIT 1"
        ).fetchone()
        if child is None:
            raise ValueError("实例须已登记当前合成儿童")
        scale_table = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='assessment_scale_versions'"
        ).fetchone()
        if (
            scale_table
            and connection.execute(
                "SELECT 1 FROM assessment_scale_versions WHERE origin<>'synthetic' LIMIT 1"
            ).fetchone()
        ):
            raise ValueError("该实例含正式量表，拒绝工程演示发布")
        operator = connection.execute(
            "SELECT 1 FROM identity_users u WHERE u.user_id=? AND u.identity_provider='local_research' "
            "AND u.status='active' AND NOT EXISTS ("
            "SELECT 1 FROM identity_roles r WHERE r.user_id=u.user_id AND r.role='child')",
            (str(args.reviewed_by),),
        ).fetchone()
        if operator is None:
            raise ValueError("审核人须使用本实例已登记的有效合成工程操作账号")


def approvals(args: Arguments) -> tuple[ScaleApproval, ...]:
    if not args.synthetic_only or not args.confirm_engineering_review:
        raise ValueError("发布需要显式合成限制和已完成的独立工程审核")
    if not args.reviewed_at <= utc_now() < args.expires_at:
        raise ValueError("请提供实际审核时间和当前有效的演示许可截止时间")
    original = AuthoredObservations.model_validate_json(read_file(SOURCE, MANIFEST_LIMIT))
    if {item.type for item in original.sets} != ASSESSMENTS:
        raise ValueError("请分别提供构音观察、表达观察和复评观察")
    author = identity(args.run, "original-observation-author")
    if args.reviewed_by == author:
        raise ValueError("演示内容编写人与工程审核人须独立")
    authorization = (
        AUTHORIZATION
        if args.run == DEFAULT_RUN
        else f"用户授权在 {args.run} 私有合成实例通过受登录保护的网站联测使用原创非临床题。"
    )
    result = []
    for item in original.sets:
        key = f"{item.type}/v{original.version}"
        version = identity(args.run, f"version/{key}")
        scale = ScaleManifest(
            snapshot=ScaleSnapshot(
                scale_id=identity(args.run, f"scale/{item.type}"),
                scale_version_id=version,
                version=original.version,
                title=item.title,
                type=item.type,
                kind="demonstration",
                questions=tuple(
                    ScaleQuestion(
                        question_id=identity(args.run, f"question/{key}/{question.key}"),
                        prompt=question.prompt,
                        target=question.target,
                        required=True,
                    )
                    for question in item.questions
                ),
            ),
            data_origin="synthetic",
            age_range=AgeRange(min_years=1, max_years=17),
            created_by=author,
            scoring=None,
            source=f"{authorization}题目为项目原创文字观察。范围限界面与工作流演示，年龄字段只用于合成档案筛选。",
            license=ScaleLicense(
                license_ref=f"{args.run}-engineering-observation-v{original.version}",
                rights_holder="声伴项目原创演示素材",
                scope="engineering_demonstration",
                terms=f"{authorization}允许无录音文字观察，演示完成只表示已保存指定题目的观察。",
                expires_at=args.expires_at,
            ),
        )
        result.append(
            ScaleApproval(
                scale=scale,
                review_ref=identity(args.run, f"review/{version}/{args.reviewed_by}/{args.reviewed_at.isoformat()}"),
                review_version=f"engineering-demo-v{original.version}",
                reviewed_by=args.reviewed_by,
                reviewed_at=args.reviewed_at,
                review_status="approved",
                expires_at=args.expires_at,
            )
        )
    return tuple(result)


def publish(args: Arguments) -> tuple[ScaleOption, ...]:
    settings = private_store(args.run)
    selected = approvals(args)
    with store_lease(settings):
        verify_store(settings, args)
        publisher = LocalAssessmentScalePublisher(settings)
        published = []
        with TemporaryDirectory(dir=settings.database_path.parent, prefix=".assessment-packages-") as scratch:
            directory = Path(scratch)
            for item in selected:
                kind = item.scale.snapshot.type
                scale, review = directory / f"{kind}.scale.json", directory / f"{kind}.approval.json"
                scale.write_text(item.scale.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8")
                review.write_text(item.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8")
                published.append(publisher.publish(scale, review).option())
    return tuple(published)


def instant(value: str) -> datetime:
    try:
        return TypeAdapter(Instant).validate_python(value)
    except ValidationError:
        raise argparse.ArgumentTypeError("时间须包括日期、时间和时区") from None


def main() -> int:
    parser = argparse.ArgumentParser(description="发布私有合成实例的原创工程演示观察题", allow_abbrev=False)
    parser.add_argument("--run", default=DEFAULT_RUN, help="已准备的私有合成演示实例名（默认 %(default)s）")
    parser.add_argument("--synthetic-only", required=True, action="store_true")
    parser.add_argument("--confirm-engineering-review", required=True, action="store_true")
    parser.add_argument("--reviewed-by", required=True, type=UUID)
    parser.add_argument("--reviewed-at", required=True, type=instant)
    parser.add_argument("--expires-at", required=True, type=instant)
    args = parser.parse_args(namespace=Arguments())
    os.umask(0o077)
    try:
        result = publish(args)
        print(TypeAdapter(tuple[ScaleOption, ...]).dump_json(result, by_alias=True, indent=2).decode())
        return 0
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except ValidationError as error:
        field = error.errors(include_input=False, include_context=False, include_url=False)[0]
        print(f"演示题字段无法核对。{'.'.join(map(str, field['loc']))} {field['msg']}", file=sys.stderr)
    except (ValueError, RecoveryError) as error:
        print(str(error), file=sys.stderr)
    except (OSError, sqlite3.Error):
        print(f"演示发布未完成，请核对 {args.run} 的私有资料库、演示清单及来源文件。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
