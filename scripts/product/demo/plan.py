import argparse
import os
import re
import sqlite3
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from pydantic import ConfigDict

from shenban.product.access import ProductAccess
from shenban.product.contents.importer import MANIFEST_LIMIT
from shenban.product.contents.storage import read_file
from shenban.product.database import ProductSettings, connect
from shenban.product.demo_content.publish import demo_database
from shenban.product.errors import ApiModel, ProductError
from shenban.product.grants.ownership import require_owner
from shenban.product.identity.models import ActiveSession
from shenban.product.notifications.schema import SCHEMA as DELIVERY_SCHEMA
from shenban.product.plans.models import CreateDraft, PlanVersion, PublicationReceipt, PublishPlan, TaskInput
from shenban.product.plans.publication import Publications
from shenban.product.plans.service import Plans
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.training_tasks.schema import SCHEMA as TASK_SCHEMA

DEFAULT_CONTENT_VERSION = UUID("e50bbe21-a9f2-5231-867f-51623873ad6a")


class Arguments(argparse.Namespace):
    run: str
    date: date
    content_version: UUID
    publish: bool


class DemoOwner(ApiModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    guardian_id: UUID
    child_id: UUID
    data_origin: Literal["synthetic"]


def require_private_file(path: Path) -> None:
    info = path.lstat()
    if not S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("授权清单和资料库须为当前用户独占的本机演示文件。")


def select_demo(run: str) -> tuple[ProductSettings, DemoOwner]:
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", run):
        raise ValueError("演示实例名须使用小写字母、数字或连字符，并以字母开头。")
    root = Path(__file__).resolve().parents[3]
    directory = root / "outputs/family-demo" / run
    info = directory.lstat()
    if (
        not S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or directory.resolve(strict=True) != directory
    ):
        raise ValueError("请选择项目内当前用户独占的合成演示实例目录。")
    database, manifest = directory / "product.sqlite3", directory / "access.json"
    require_private_file(database)
    require_private_file(manifest)
    selected = demo_database(root, database)
    owner = DemoOwner.model_validate_json(read_file(manifest, MANIFEST_LIMIT))
    return ProductSettings(database_path=selected, allow_synthetic_data=True), owner


def current_timezone(access: ProductAccess, plans: Plans, session: ActiveSession, target: DemoOwner) -> str:
    with plans.transaction() as connection:
        owner = require_owner(
            connection, access.settings, access.identities, session, str(target.child_id), access.clock()
        )
        scope = plans.permissions.authorize(connection, session, target.child_id, None, write=True)
        if owner.data_origin != "synthetic" or scope.child.data_origin != "synthetic" or scope.editor != "guardian":
            raise ValueError("本入口要求当前合成儿童的有效主监护关系及必要服务同意。")
        return scope.timezone


def published_receipt(plans: Plans, session: ActiveSession, draft: PlanVersion) -> PublicationReceipt | None:
    with plans.transaction() as connection:
        plans.permissions.authorize(connection, session, draft.child_id, None, write=True)
        row = connection.execute(
            "SELECT plan_version_id,version,delivery_id,effective_at,scheduled_count "
            "FROM product_plan_publications WHERE child_id=? AND draft_version_id=?",
            (str(draft.child_id), str(draft.plan_version_id)),
        ).fetchone()
    if row is None:
        return None
    return PublicationReceipt(
        plan_version_id=row["plan_version_id"],
        version=row["version"],
        delivery_id=row["delivery_id"],
        effective_at=datetime.fromtimestamp(row["effective_at"], UTC),
        scheduled_count=row["scheduled_count"],
    )


def register(args: Arguments, access: ProductAccess, session: ActiveSession, target: DemoOwner) -> int:
    plans = Plans(access)
    timezone = current_timezone(access, plans, session, target)
    today = access.clock().astimezone(ZoneInfo(timezone)).date()
    if args.date not in (today, today + timedelta(days=1)):
        raise ValueError("演示安排须在儿童家庭时区的当天或次日生效。")
    task = TaskInput(
        name="日常词语跟读（合成演示）",
        content_version_id=args.content_version,
        weekday_mask=1 << args.date.weekday(),
        days=1,
        minutes_per_day=5,
    )
    body = CreateDraft(
        goal="合成演示的日常词语练习",
        start_date=args.date,
        end_date=args.date,
        timezone=timezone,
        tasks=(task,),
    )
    scope = f"urn:shenban:synthetic-demo-training-plan:v1:{target.child_id}:{args.date}:{args.content_version}"
    draft_key = uuid5(NAMESPACE_URL, scope + ":draft")
    draft = plans.create(session, target.child_id, None, body, draft_key, str(uuid4()))
    print("训练计划草稿回执", flush=True)
    print(draft.model_dump_json(by_alias=True, indent=2), flush=True)

    if (prior := published_receipt(plans, session, draft)) is not None:
        print("该草稿已有实际发布回执", flush=True)
        print(prior.model_dump_json(by_alias=True, indent=2), flush=True)
        return 0

    with connect(access.settings) as connection:
        connection.executescript(DELIVERY_SCHEMA + TASK_SCHEMA)
    publications = Publications(plans)
    preview = publications.preview(session, draft.plan_id, None, args.date)
    if (preview.draft_version_id, preview.revision) != (draft.plan_version_id, draft.revision):
        raise ValueError("这份演示草稿已有其他修改，请在家长训练计划页核对当前版本。")
    print("当前会话的实际发布预览", flush=True)
    print(preview.model_dump_json(by_alias=True, indent=2), flush=True)
    if not args.publish:
        return 0

    print("请核对儿童、日期、内容及预计分钟，输入「发布」确认。", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip() != "发布":
        print("草稿已保留，可稍后确认发布。", file=sys.stderr)
        return 2

    request = PublishPlan(
        expected_revision=preview.revision,
        effective_at=preview.effective_at,
        preview_hash=preview.preview_hash,
    )
    publish_key = uuid5(NAMESPACE_URL, scope + ":publish")
    receipt = publications.publish(session, draft.plan_id, None, request, publish_key, str(uuid4()))
    print("实际计划发布与排程回执", flush=True)
    print(receipt.model_dump_json(by_alias=True, indent=2), flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="登记合成演示库中的训练草稿，核对预览后可确认发布")
    parser.add_argument("--synthetic-only", action="store_true", required=True)
    parser.add_argument("--run", required=True, help="已准备的私有演示实例名")
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="家庭时区生效日 YYYY-MM-DD")
    parser.add_argument("--content-version", type=UUID, default=DEFAULT_CONTENT_VERSION)
    parser.add_argument("--publish", action="store_true", help="显示预览后接受明确的发布确认")
    args = parser.parse_args(namespace=Arguments())
    try:
        settings, target = select_demo(args.run)
        os.environ["SHENBAN_SYNTHETIC_PLAN_PUBLISH"] = "1"
        access = ProductAccess(settings)
        credential = access.identities.issue(str(target.guardian_id), access.clock())
        session = access.identities.exchange(credential.credential, access.clock())
        try:
            return register(args, access, session, target)
        finally:
            access.identities.revoke(session, access.clock())
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except (ValueError, RecoveryError) as error:
        print(str(error), file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("无法读取或登记演示训练安排，请核对私有实例和已发布课件。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
