import hashlib
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from shenban.product.contents.catalog import CatalogEntry
from shenban.product.contents.models import ContentVersion, Rights, StoredAsset
from shenban.product.contents.package import ContentPackage, ImportReceipt, PublishApproval, Snapshot, Withdrawal
from shenban.product.contents.schema import initialize
from shenban.product.contents.storage import (
    MEDIA_LIMIT,
    available,
    install_object,
    object_root,
    package_file,
    read_file,
    validate_media,
)
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError

MANIFEST_LIMIT = 4 * 1024 * 1024
EVIDENCE_LIMIT = 16 * 1024 * 1024


def prepare(path: Path, stage: Path) -> Snapshot:
    package = ContentPackage.model_validate_json(read_file(path, MANIFEST_LIMIT))
    assets: list[StoredAsset] = []
    for entry in package.files:
        payload = package_file(path.parent, entry.file, MEDIA_LIMIT)
        validate_media(payload, entry.mime)
        digest = hashlib.sha256(payload).hexdigest()
        assets.append(StoredAsset(asset_id=entry.asset_id, mime=entry.mime, byte_size=len(payload), sha256=digest))
        temporary = stage / digest
        if not temporary.exists():
            temporary.write_bytes(payload)
    return Snapshot(**package.model_dump(exclude={"files"}), assets=tuple(assets))


def receipt(conn: sqlite3.Connection, version_id: UUID) -> ImportReceipt:
    row = conn.execute(
        "SELECT v.origin,v.digest,CASE WHEN w.version_id IS NOT NULL THEN 'withdrawn' "
        "WHEN p.version_id IS NOT NULL THEN 'published' ELSE 'staged' END FROM content_versions v "
        "LEFT JOIN content_publications p USING(version_id) LEFT JOIN content_withdrawals w USING(version_id) "
        "WHERE v.version_id = ?",
        (str(version_id),),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有对应的已导入版本")
    return ImportReceipt(version_id=version_id, data_origin=row[0], snapshot_digest=row[1], state=row[2])


def conflict(message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message)


def require_current_approval(approval: PublishApproval, now: datetime) -> None:
    if now < approval.valid_from or (approval.expires_at is not None and now >= approval.expires_at):
        raise ProductError(410, "RESOURCE_EXPIRED", "版权授权当前未生效或已经到期")


class LocalContentImport:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings, self.clock = settings, clock
        self.root = object_root(settings)
        initialize(settings)

    def check_origin(self, origin: str) -> None:
        if origin == "synthetic" and not self.settings.allow_synthetic_data:
            raise ProductError(403, "GRANT_DENIED", "当前资料库未开启合成资料导入")

    def stage(self, path: Path) -> ImportReceipt:
        with tempfile.TemporaryDirectory(prefix="shenban-content-") as scratch:
            staging = Path(scratch)
            record = prepare(path, staging)
            self.check_origin(record.data_origin)
            snapshot = record.model_dump_json(by_alias=True)
            digest = hashlib.sha256(snapshot.encode()).hexdigest()
            with connect(self.settings) as conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT digest FROM content_versions WHERE version_id = ?", (str(record.version_id),)
                ).fetchone()
                if existing is not None:
                    if existing[0] != digest:
                        raise conflict("相同版本标识不能覆盖已登记的内容或资产")
                    self.install_media(staging, record)
                    return receipt(conn, record.version_id)
                lineage = conn.execute(
                    "SELECT origin,type,version FROM content_versions WHERE content_id = ?", (str(record.content_id),)
                ).fetchall()
                if any(
                    (row[0], row[1]) != (record.data_origin, record.type) or row[2] == record.version for row in lineage
                ):
                    raise conflict("同一内容的资料来源和类型必须一致，版本号不能重复")
                for asset in record.assets:
                    pair = (asset.sha256, asset.mime)
                    previous = conn.execute(
                        "SELECT digest,mime FROM content_asset_ids WHERE asset_id = ?", (str(asset.asset_id),)
                    ).fetchone()
                    if previous is not None and tuple(previous) != pair:
                        raise conflict("此资产标识已绑定不同媒体，变更媒体需使用新的资产标识")
                    conn.execute("INSERT OR IGNORE INTO content_asset_ids VALUES (?,?,?)", (str(asset.asset_id), *pair))
                conn.execute(
                    "INSERT INTO content_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(record.version_id),
                        str(record.content_id),
                        record.version,
                        record.data_origin,
                        record.type,
                        record.locale.casefold(),
                        record.category,
                        record.age_band,
                        self.clock().timestamp(),
                        digest,
                        snapshot,
                    ),
                )
                self.install_media(staging, record)
                return receipt(conn, record.version_id)

    def install_media(self, staging: Path, record: Snapshot) -> None:
        for asset in record.assets:
            install_object(self.root, asset, read_file(staging / asset.sha256, asset.byte_size))

    def publish(self, path: Path) -> ImportReceipt:
        approval = PublishApproval.model_validate_json(read_file(path, MANIFEST_LIMIT))
        self.check_origin(approval.data_origin)
        license_doc = package_file(path.parent, approval.license_document, EVIDENCE_LIMIT)
        review_doc = package_file(path.parent, approval.review_document, EVIDENCE_LIMIT)
        decision = approval.model_dump_json(by_alias=True, exclude={"license_document", "review_document"})
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = self.clock()
            current = receipt(conn, approval.version_id)
            if current.data_origin != approval.data_origin or current.snapshot_digest != approval.snapshot_digest:
                raise conflict("版权或审核资料与导入版本、资料来源或内容摘要不一致")
            row = conn.execute(
                "SELECT snapshot,created_at FROM content_versions WHERE version_id = ?", (str(approval.version_id),)
            ).fetchone()
            content = Snapshot.model_validate_json(row[0])
            if approval.reviewed_by == content.created_by or approval.reviewed_at > now:
                raise ValueError("需要与作者独立且已经完成的专业审核")
            require_current_approval(approval, now)
            if current.state == "withdrawn":
                raise conflict("该版本已下架，不能覆盖原记录重新上架")
            if not all(available(self.root, a) for a in content.assets):
                raise ValueError("已导入媒体缺失或已改变，请核对后再次提交")
            now = self.clock()
            require_current_approval(approval, now)
            if current.state == "published":
                original = conn.execute(
                    "SELECT approval,license_document,review_document FROM content_publications WHERE version_id = ?",
                    (str(approval.version_id),),
                ).fetchone()
                if tuple(original) != (decision, license_doc, review_doc):
                    raise conflict("该版本的既有许可与审核记录不能被替换")
                return current
            newer = conn.execute(
                "SELECT 1 FROM content_versions v JOIN content_publications p USING(version_id) "
                "WHERE content_id = ? AND version >= ?",
                (str(content.content_id), content.version),
            ).fetchone()
            if newer is not None:
                raise conflict("当前内容已发布较高版本，不能用较旧版本替代")
            fields = content.model_dump(exclude={"assets", "pages", "items"})
            rights = approval.model_dump(include=set(Rights.model_fields))
            summary = ContentVersion(
                **fields,
                **rights,
                assets=tuple(asset.asset_id for asset in content.assets),
                review_status=approval.review_status,
                page_count=len(content.pages),
                item_count=len(content.items),
                available=True,
                unavailable_asset_ids=(),
                created_at=datetime.fromtimestamp(row[1], UTC),
                updated_at=now,
                published_at=now,
            )
            entry = CatalogEntry(summary=summary, media=content.assets)
            conn.execute(
                "INSERT INTO content_publications (version_id,published_at,valid_from,expires_at,entry,approval,"
                "license_document,review_document) VALUES (?,?,?,?,?,?,?,?)",
                (
                    str(content.version_id),
                    now.timestamp(),
                    approval.valid_from.timestamp(),
                    approval.expires_at.timestamp() if approval.expires_at is not None else None,
                    entry.model_dump_json(by_alias=True),
                    decision,
                    license_doc,
                    review_doc,
                ),
            )
            return receipt(conn, content.version_id)

    def withdraw(self, request: Withdrawal) -> ImportReceipt:
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = receipt(conn, request.version_id)
            self.check_origin(current.data_origin)
            if current.state == "staged":
                raise conflict("该版本尚未上架")
            previous = conn.execute(
                "SELECT actor_id,reason FROM content_withdrawals WHERE version_id = ?", (str(request.version_id),)
            ).fetchone()
            if previous is not None and tuple(previous) != (str(request.withdrawn_by), request.reason):
                raise conflict("不能替换已保存的下架记录")
            conn.execute(
                "INSERT OR IGNORE INTO content_withdrawals VALUES (?,?,?,?)",
                (str(request.version_id), str(request.withdrawn_by), request.reason, self.clock().timestamp()),
            )
            return receipt(conn, request.version_id)
