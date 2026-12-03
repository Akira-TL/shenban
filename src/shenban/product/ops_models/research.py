from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, Field

from shenban.product.ops_models.contracts import Evaluation, Metric, ModelVersion

BASE_REPORTS = ("docs/experiments/whisper-small-dev.json", "docs/experiments/whisper-small-test.json")
ADAPTED_REPORTS = (
    "docs/experiments/whisper-small-lora-v1/adapted-dev.json",
    "docs/experiments/whisper-small-lora-v1/adapted-test.json",
)
PROJECT_ROOT = Path(__file__).resolve().parents[4]
REPORT_LIMIT = 256 * 1024


def research_id(kind: str, identity: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"shenban:mdsc:research:{kind}:{identity}")


class BaseModelSource(BaseModel):
    repo_id: Literal["openai/whisper-small"]
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    language: Literal["zh"]
    task: Literal["transcribe"]
    max_new_tokens: int = Field(gt=0)
    num_beams: int = Field(gt=0)
    precision: str = Field(min_length=1)
    seed: int


class TrainingSettings(BaseModel):
    version: str = Field(min_length=1)
    purpose: Literal["noncommercial_research"]


class Training(BaseModel):
    settings: TrainingSettings
    selected_checkpoint: str
    global_step: int = Field(gt=0)


class Adapter(BaseModel):
    training: Training


class EvaluationData(BaseModel):
    dataset_version: Literal["mdsc-prepared-v1"]
    group: Literal["Uncontrol"]
    manifest: str
    training_speakers: tuple[str, ...]
    validation_speakers: tuple[str, ...]
    test_speakers: tuple[str, ...]
    validation_samples: int = Field(gt=0)
    test_samples: int = Field(gt=0)


class Run(BaseModel):
    model: BaseModelSource
    data: EvaluationData
    adapter: Adapter | None = None
    split: Literal["dev", "test"]
    batch_size: int = Field(gt=0)
    normalization_version: str = Field(min_length=1)
    torch_version: str
    transformers_version: str
    converter_version: str
    gpu_name: str


class Score(BaseModel):
    cer: float = Field(ge=0, allow_inf_nan=False)
    errors: int = Field(ge=0)
    reference_characters: int = Field(gt=0)


class Report(BaseModel):
    run: Run
    samples: int = Field(gt=0)
    score: Score
    exact_matches: int = Field(ge=0)
    real_time_factor: float = Field(ge=0, allow_inf_nan=False)
    optimizer_steps: Literal[0]


def read_report(root: Path, relative: str) -> Report:
    with (root / relative).open("rb") as file:
        data = file.read(REPORT_LIMIT + 1)
    if len(data) > REPORT_LIMIT:
        raise ValueError
    return Report.model_validate_json(data)


def evaluation(report: Report, relative: str) -> Evaluation:
    run, count, score = report.run, report.samples, report.score
    data, model = run.data, run.model
    dev = run.split == "dev"
    speakers = data.validation_speakers if dev else data.test_speakers
    groups = (data.training_speakers, data.validation_speakers, data.test_speakers)
    combined = tuple(user for group in groups for user in group)
    if (
        not speakers
        or len(set(combined)) != len(combined)
        or count != (data.validation_samples if dev else data.test_samples)
    ):
        raise ValueError
    cohort = research_id("cohort", data.model_dump_json() + f":{run.split}")
    protocol = research_id(
        "protocol",
        f"{model.model_dump_json()}:{run.batch_size}:{run.normalization_version}:"
        f"{run.torch_version}:{run.transformers_version}:{run.converter_version}:{run.gpu_name}",
    )
    return Evaluation(
        evaluation_report_id=research_id("evaluation", relative),
        dataset_version=data.dataset_version,
        population="成人普通话构音障碍说话者",
        split="validation" if dev else "test",
        normalization_version=run.normalization_version,
        protocol_version=str(protocol),
        cohort_ref=str(cohort),
        source_ref=relative,
        sample_count=count,
        speaker_count=len(speakers),
        metrics=(
            Metric(
                key="cer",
                value=score.cer,
                unit="ratio",
                sample_count=count,
                numerator=score.errors,
                denominator=score.reference_characters,
            ),
            Metric(key="exact_matches", value=report.exact_matches, unit="samples", sample_count=count),
            Metric(key="real_time_factor", value=report.real_time_factor, unit="ratio", sample_count=count),
        ),
    )


def version(root: Path, sources: tuple[str, str], *, adapted: bool) -> ModelVersion:
    reports = tuple(read_report(root, relative) for relative in sources)
    dev, test = reports
    run = test.run
    if dev.run.split != "dev" or run.split != "test" or dev.run.model != run.model or dev.run.data != run.data:
        raise ValueError
    if (run.adapter is not None) != adapted or dev.run.adapter != run.adapter:
        raise ValueError
    model_ref = f"{run.model.repo_id}@{run.model.revision}"
    artifact_path = root / "models" / "whisper-small" / "model.safetensors"
    title = run.model.revision
    artifact_ref = model_ref
    if run.adapter is not None:
        training = run.adapter.training
        checkpoint = Path(training.selected_checkpoint).name
        if not checkpoint.startswith("checkpoint-") or not checkpoint.removeprefix("checkpoint-").isdigit():
            raise ValueError
        title = training.settings.version
        artifact_ref = f"{title}/{checkpoint} · {model_ref}"
        artifact_path = root / "models" / "whisper-small-lora-v1" / "adapter" / "adapter_model.safetensors"
    return ModelVersion(
        model_id=research_id("model", run.model.repo_id),
        version_id=research_id("version", artifact_ref),
        family="general_asr",
        version=title,
        scope="research",
        artifact_ref=artifact_ref,
        artifact_status="present" if artifact_path.is_file() else "unverified",
        evaluations=tuple(evaluation(report, relative) for report, relative in zip(reports, sources, strict=True)),
    )


def research_versions(root: Path = PROJECT_ROOT) -> tuple[ModelVersion, ...]:
    versions = []
    for sources, adapted in ((BASE_REPORTS, False), (ADAPTED_REPORTS, True)):
        try:
            versions.append(version(root, sources, adapted=adapted))
        except (OSError, ValueError):
            continue
    return tuple(versions)
