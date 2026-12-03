import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from shenban.product.contents.importer import EVIDENCE_LIMIT, MANIFEST_LIMIT, LocalContentImport, prepare
from shenban.product.contents.package import ImportReceipt, PublishApproval
from shenban.product.contents.storage import package_file, read_file
from shenban.product.database import ProductSettings, utc_now
from shenban.product.demo_content.assembly import DEMO_AUTHOR, STRUCTURAL_CHECKER, BundleIndex
from shenban.product.recovery.ledger import require_synthetic_store


def demo_database(project: Path, selected: Path) -> Path:
    path = selected.resolve(strict=True)
    if path != selected.absolute() or not path.is_file() or not path.is_relative_to(project / "outputs"):
        raise ValueError("请选择项目 outputs 下实际存在的独立演示资料库")
    if path == (project / ProductSettings().database_path).resolve():
        raise ValueError("默认产品资料库不接受这个演示导入入口")
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("BEGIN")
        require_synthetic_store(connection)
        if (
            connection.execute(
                "SELECT 1 FROM identity_users WHERE identity_provider='local_research' LIMIT 1"
            ).fetchone()
            is None
        ):
            raise ValueError("请选择已经初始化并登记本地演示账号的合成资料库")
    return path


def prepare_batch(bundle: Path, scratch: Path) -> tuple[tuple[Path, Path], ...]:
    bundle = bundle.resolve(strict=True)
    index = BundleIndex.model_validate_json(read_file(bundle / "bundle.json", MANIFEST_LIMIT))
    now = utc_now()
    if not index.assembled_at <= now < index.expires_at or not index.entries:
        raise ValueError("演示包尚未生效、已经到期或缺少内容")
    if len({entry.version_id for entry in index.entries}) != len(index.entries):
        raise ValueError("演示目录含有重复版本标识")
    packages = []
    for entry in index.entries:
        manifest = bundle / entry.package_path
        approval_path = bundle / entry.approval_path
        payload = package_file(bundle, entry.approval_path, MANIFEST_LIMIT)
        approval = PublishApproval.model_validate_json(payload)
        package_file(bundle, entry.package_path, MANIFEST_LIMIT)
        snapshot = prepare(manifest, scratch)
        digest = hashlib.sha256(snapshot.model_dump_json(by_alias=True).encode()).hexdigest()
        if (
            snapshot.data_origin != "synthetic"
            or snapshot.created_by != DEMO_AUTHOR
            or snapshot.version != index.version
            or approval.data_origin != "synthetic"
            or approval.reviewed_by != STRUCTURAL_CHECKER
            or approval.review_version != "demo-structure-v1"
            or approval.license_version != "demo-purpose-v1"
            or not approval.valid_from <= now < index.expires_at
            or approval.expires_at != index.expires_at
            or approval.reviewed_at > now
            or (snapshot.version_id, approval.version_id) != (entry.version_id, entry.version_id)
            or (entry.snapshot_digest, approval.snapshot_digest) != (digest, digest)
        ):
            raise ValueError(f"演示批准资料与包版本、摘要或使用期限不一致：{entry.key}")
        package_file(bundle, approval.license_document, EVIDENCE_LIMIT)
        package_file(bundle, approval.review_document, EVIDENCE_LIMIT)
        packages.append((manifest, approval_path))
    return tuple(packages)


def publish_demo(project: Path, bundle: Path, database: Path) -> tuple[ImportReceipt, ...]:
    selected = demo_database(project.resolve(), database)
    with TemporaryDirectory(prefix="shenban-demo-catalog-") as work:
        packages = prepare_batch(bundle, Path(work))
    catalog = LocalContentImport(ProductSettings(database_path=selected, allow_synthetic_data=True))
    result = []
    for manifest, approval in packages:
        staged = catalog.stage(manifest)
        if staged.state == "withdrawn":
            raise ValueError(f"该演示内容版本已下架，请使用新版本：{staged.version_id}")
        result.append(catalog.publish(approval))
    return tuple(result)
