from datetime import datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from shenban.product.assessment_scales.models import (
    AssessmentType,
    ScaleApproval,
    ScaleLicense,
    ScaleManifest,
    ScaleQuestion,
    ScaleSnapshot,
)
from shenban.product.assessment_scales.publisher import LocalAssessmentScalePublisher
from shenban.product.contents.models import AgeRange
from shenban.product.database import ProductSettings

DEMONSTRATIONS: dict[AssessmentType, tuple[str, tuple[tuple[str, str | None, bool], ...]]] = {
    "articulation": ("构音工程演示", (("请说‘布’。", "b", True), ("请说‘泡泡’。", "p", True))),
    "expression_social": (
        "表达与社交工程演示",
        (
            ("你想邀请伙伴一起玩，会怎么开口？", None, True),
            ("没听清时，你会怎样请对方再说一遍？", None, True),
            ("看到小车后，说一句你想做的事。", None, False),
        ),
    ),
    "reassessment": ("阶段性复评工程演示", (("回顾上次的游戏，说说这次你想怎样表达自己的想法。", None, True),)),
}


def engineering_scale(assessment_type: AssessmentType, *, version: int = 1) -> ScaleManifest:
    title, prompts = DEMONSTRATIONS[assessment_type]
    scale_id = uuid5(NAMESPACE_URL, f"shenban:assessment-scale:test:{assessment_type}")
    snapshot = ScaleSnapshot(
        scale_id=scale_id,
        scale_version_id=uuid5(scale_id, f"version:{version}"),
        version=version,
        title=title,
        type=assessment_type,
        kind="demonstration",
        questions=tuple(
            ScaleQuestion(
                question_id=uuid5(scale_id, f"question:{index}"), prompt=prompt, target=target, required=required
            )
            for index, (prompt, target, required) in enumerate(prompts)
        ),
    )
    return ScaleManifest(
        snapshot=snapshot,
        data_origin="synthetic",
        age_range=AgeRange(min_years=4, max_years=12),
        source="声伴量表目录合成测试题",
        license=ScaleLicense(
            license_ref="shenban-assessment-engineering-test",
            rights_holder="声伴工程测试素材",
            scope="engineering_demonstration",
            terms="仅用于合成评估资料的工程测试。",
        ),
        created_by=uuid5(NAMESPACE_URL, "shenban:assessment-scale:test:author"),
    )


def engineering_approval(scale: ScaleManifest, now: datetime) -> ScaleApproval:
    return ScaleApproval(
        scale=scale,
        review_ref=uuid5(scale.snapshot.scale_version_id, "engineering-review"),
        review_version="engineering-test-v1",
        reviewed_by=uuid5(NAMESPACE_URL, "shenban:assessment-scale:test:reviewer"),
        reviewed_at=now - timedelta(minutes=1),
        review_status="approved",
        expires_at=now + timedelta(days=7),
    )


def write_material(directory: Path, scale: ScaleManifest, approval: ScaleApproval) -> tuple[Path, Path]:
    version_id = scale.snapshot.scale_version_id
    manifest_path = directory / f"{version_id}.scale.json"
    approval_path = directory / f"{version_id}.approval.json"
    manifest_path.write_text(scale.model_dump_json(by_alias=True), encoding="utf-8")
    approval_path.write_text(approval.model_dump_json(by_alias=True), encoding="utf-8")
    return manifest_path, approval_path


def publish_demo_scales(
    settings: ProductSettings,
    directory: Path,
    *,
    now: datetime,
    types: tuple[AssessmentType, ...] = ("articulation", "expression_social"),
) -> tuple[ScaleSnapshot, ...]:
    publisher = LocalAssessmentScalePublisher(settings, lambda: now)
    installed: list[ScaleSnapshot] = []
    for assessment_type in types:
        scale = engineering_scale(assessment_type)
        installed.append(publisher.publish(*write_material(directory, scale, engineering_approval(scale, now))))
    return tuple(installed)
