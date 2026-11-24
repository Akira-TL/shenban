from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from shenban.records import PreparedSample, Record, Split


class DataSelection(Record):
    manifest: Path = Path("data/processed/mdsc-prepared-v1/manifest.jsonl")
    dataset_version: Literal["mdsc-prepared-v1"] = "mdsc-prepared-v1"
    group: Literal["Uncontrol"] = "Uncontrol"
    training_speakers: tuple[str, ...]
    validation_speakers: tuple[str, ...]
    test_speakers: tuple[str, ...]
    train_samples: int = Field(ge=1)
    validation_samples: int = Field(ge=1)
    test_samples: int = Field(ge=1)

    @model_validator(mode="after")
    def disjoint_speakers(self) -> Self:
        groups = (self.training_speakers, self.validation_speakers, self.test_speakers)
        if any(not group or len(group) != len(set(group)) for group in groups):
            raise ValueError("说话者集合不能为空或重复")
        if any(set(left) & set(right) for index, left in enumerate(groups) for right in groups[index + 1 :]):
            raise ValueError("训练、验证、测试说话者必须隔离")
        return self

    def expected(self, split: Split) -> tuple[tuple[str, ...], int]:
        if split == "train":
            return self.training_speakers, self.train_samples
        if split == "dev":
            return self.validation_speakers, self.validation_samples
        return self.test_speakers, self.test_samples


def load_selection(path: Path = Path("configs/data-splits.json")) -> DataSelection:
    return DataSelection.model_validate_json(path.read_text())


def load_split(selection: DataSelection, split: Split) -> list[PreparedSample]:
    records = [PreparedSample.model_validate_json(line) for line in selection.manifest.read_text().splitlines()]
    if any(sample.dataset_version != selection.dataset_version for sample in records):
        raise ValueError("数据版本不符")
    if len({sample.sample_id for sample in records}) != len(records):
        raise ValueError("清单样本标识重复")
    subset = "main" if split == "train" else "eval"
    selected = sorted(
        (
            sample
            for sample in records
            if sample.group == selection.group and sample.split == split and sample.subset == subset
        ),
        key=lambda sample: sample.sample_id,
    )
    speakers, count = selection.expected(split)
    if len(selected) != count or {sample.speaker_id for sample in selected} != set(speakers):
        raise ValueError("样本数量或说话者集合与固定协议不符")
    root = selection.manifest.parent.resolve()
    for sample in selected:
        audio = (root / sample.audio_path).resolve()
        if not audio.is_relative_to(root) or not audio.is_file():
            raise ValueError(f"音频路径越界或缺失：{sample.sample_id}")
    return selected
