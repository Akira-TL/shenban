from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict, cast

import torch
from torch import Tensor
from torch.nn.utils.rnn import pad_sequence
from torch.utils.data import Dataset

from shenban.asr.runtime import ProcessorAssets
from shenban.preparation import prepare_audio
from shenban.records import PreparedSample


class ModelBatch(TypedDict):
    input_features: Tensor
    attention_mask: Tensor
    labels: Tensor


@dataclass(frozen=True)
class TrainingExample:
    input_features: Tensor
    attention_mask: Tensor
    labels: Tensor


def pad_labels(sequences: Sequence[Tensor], decoder_start_token_id: int) -> Tensor:
    if not sequences or any(sequence.ndim != 1 or not sequence.numel() for sequence in sequences):
        raise ValueError("目标词元序列不能为空且必须为一维")
    labels = pad_sequence(list(sequences), batch_first=True, padding_value=-100)
    if bool(torch.all(labels[:, 0] == decoder_start_token_id)):
        labels = labels[:, 1:]
    if not labels.shape[1]:
        raise ValueError("目标序列只有起始词元")
    return labels


class AudioDataset(Dataset[TrainingExample]):
    def __init__(self, records: list[PreparedSample], root: Path, processor: ProcessorAssets, max_tokens: int) -> None:
        self.records = records
        self.root = root
        self.processor = processor
        self.max_tokens = max_tokens

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, index: int) -> TrainingExample:
        sample = self.records[index]
        audio = prepare_audio((self.root / sample.audio_path).read_bytes())
        if audio.sample_rate != 16000:
            raise ValueError("训练音频必须为已准备的 16 kHz")
        batch = self.processor.feature_extractor(
            audio.signal, sampling_rate=16000, return_tensors="pt", return_attention_mask=True
        )
        encoded = self.processor.tokenizer(sample.training_text, return_tensors="pt")
        labels = cast(Tensor, encoded.input_ids)[0]
        if len(labels) - 1 > self.max_tokens:
            raise ValueError(f"目标词元超过模型容量：{sample.sample_id}")
        return TrainingExample(cast(Tensor, batch.input_features)[0], cast(Tensor, batch.attention_mask)[0], labels)


@dataclass(frozen=True)
class TrainingCollator:
    decoder_start_token_id: int

    def __call__(self, examples: list[TrainingExample]) -> ModelBatch:
        return ModelBatch(
            input_features=torch.stack([example.input_features for example in examples]),
            attention_mask=torch.stack([example.attention_mask for example in examples]),
            labels=pad_labels([example.labels for example in examples], self.decoder_start_token_id),
        )
