import os
from pathlib import Path
from uuid import UUID

from shenban.asr.personal.inference import PersonalInferenceTarget
from shenban.product.adaptation.policy import REPOSITORY, require_runtime
from shenban.product.adaptation.process import result, run_directory
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.recognition_profiles.repository import ProfileRecord
from shenban.product.recordings.files import private_directory


def target(settings: ProductSettings, record: ProfileRecord) -> PersonalInferenceTarget:
    policy = record.frozen.policy
    require_runtime(policy)
    prefix = f"run-{record.candidate.job_id}-"
    pieces = Path(record.candidate.artifact).parts
    database = settings.database_path.absolute()
    directory = database.with_name(database.name + ".adaptations")
    try:
        if len(pieces) != 2 or pieces[1] != "adapter" or not pieces[0].startswith(prefix):
            raise ValueError("档案路径无法核对")
        run = run_directory(directory, record.candidate.job_id, str(UUID(pieces[0][len(prefix) :])))
        if run.name != pieces[0]:
            raise ValueError("档案标识无法核对")
        os.close(private_directory(run))
        if result(run, record.frozen) != record.candidate.evaluation:
            raise ValueError("档案的评分记录无法核对")
    except (OSError, ProductError, ValueError):
        raise ProductError(503, "PROFILE_ARTIFACT_UNAVAILABLE", "经验证的个人识别权重暂时无法读取。") from None
    return PersonalInferenceTarget(
        model=policy.model.model_copy(update={"local_directory": REPOSITORY / policy.model.local_directory}),
        adapter_directory=run / "adapter",
        device=policy.device,
        model_version=record.model_version,
    )
