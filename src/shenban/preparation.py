import io
import shutil
import tempfile
import wave
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from numpy.typing import NDArray

from shenban.records import AuditSummary, PreparationSummary, PreparedSample, Sample


@dataclass(frozen=True)
class PreparedAudio:
    signal: NDArray[np.float32]
    sample_rate: int
    original_channels: int
    header_repaired: bool


def prepare_audio(payload: bytes, repair_header: bool = False) -> PreparedAudio:
    with wave.open(io.BytesIO(payload), "rb") as audio:
        rate, channels, width, frames = (
            audio.getframerate(),
            audio.getnchannels(),
            audio.getsampwidth(),
            audio.getnframes(),
        )
        if width != 2 or channels not in (1, 2) or audio.getcomptype() != "NONE":
            raise ValueError("只支持单/双声道 16 位 PCM")
        data = audio.readframes(frames)
    missing = frames * channels * width - len(data)
    repaired = missing != 0
    if not data or len(data) % (channels * width):
        raise ValueError("没有完整可用的音频帧")
    if repaired and not (repair_header and channels == 2 and missing == 44):
        raise ValueError("数据区长度不符且不属于允许修正的已知情形")
    samples: NDArray[np.int16] = np.frombuffer(data, dtype="<i2")
    signal = (samples.astype(np.float32) / 32768.0).reshape(-1, channels).mean(axis=1)
    return PreparedAudio(signal, rate, channels, repaired)


def missing_payloads(archive: Path, samples: list[Sample]) -> dict[tuple[str, str], bytes]:
    grouped: defaultdict[str, list[Sample]] = defaultdict(list)
    for sample in samples:
        grouped[sample.outer_member].append(sample)
    result: dict[tuple[str, str], bytes] = {}
    with ZipFile(archive) as outer:
        for name, entries in grouped.items():
            with tempfile.TemporaryFile() as temporary:
                with outer.open(name) as source:
                    shutil.copyfileobj(source, temporary)
                temporary.seek(0)
                with ZipFile(temporary) as inner:
                    for sample in entries:
                        result[name, sample.audio_member] = inner.read(sample.audio_member)
    return result


def write_audio(path: Path, prepared: PreparedAudio) -> None:
    pcm = np.clip(np.rint(prepared.signal * 32768.0), -32768, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(prepared.sample_rate)
        output.writeframes(pcm.tobytes())


def prepare_corpus(manifest: Path, archive: Path, output: Path) -> PreparationSummary:
    source_summary = AuditSummary.model_validate_json((manifest.parent / "summary.json").read_text())
    if source_summary.findings:
        raise ValueError("数据审计存在未解决的结构问题，拒绝生成训练清单")
    if output.exists():
        raise ValueError("派生输出目录已存在，请使用新的版本目录")
    samples = [Sample.model_validate_json(line) for line in manifest.read_text().splitlines()]
    missing = [s for s in samples if s.audio_path is None]
    recovered = missing_payloads(archive, missing)
    output.mkdir(parents=True)
    records: list[PreparedSample] = []
    excluded: list[str] = []
    repaired = downmixed = 0
    for sample in sorted(samples, key=lambda item: item.sample_id):
        if sample.transcript is None or any(not error.startswith("invalid_audio:") for error in sample.errors):
            excluded.append(sample.sample_id)
            continue
        payload = (
            (manifest.parent / sample.audio_path).read_bytes()
            if sample.audio_path is not None
            else recovered[sample.outer_member, sample.audio_member]
        )
        try:
            audio = prepare_audio(payload, repair_header=True)
            if audio.sample_rate != 16000 or not np.any(audio.signal) or len(audio.signal) > 480000:
                raise ValueError("格式、时长或有效语音不满足当前模型输入约定")
        except (ValueError, EOFError, wave.Error):
            excluded.append(sample.sample_id)
            continue
        relative = f"audio/{sample.group}/{sample.sample_id}.wav"
        write_audio(output / relative, audio)
        processing: list[str] = []
        if audio.header_repaired:
            processing.append("wav_data_length_repaired")
            repaired += 1
        if audio.original_channels == 2:
            processing.append("stereo_mean_to_mono")
            downmixed += 1
        records.append(
            PreparedSample(
                sample_id=sample.sample_id,
                speaker_id=sample.speaker_id,
                group=sample.group,
                split=sample.split,
                subset=sample.subset,
                audio_path=relative,
                duration_seconds=len(audio.signal) / audio.sample_rate,
                reference_text=sample.transcript.text,
                training_text=" ".join(sample.transcript.text.replace("<p>", " ").split()),
                intelligibility=sample.intelligibility,
                processing=tuple(processing),
            )
        )
    with (output / "manifest.jsonl").open("w") as stream:
        for record in records:
            stream.write(record.model_dump_json() + "\n")
    speaker_sets = [
        tuple(sorted({s.speaker_id for s in records if s.group == "Uncontrol" and s.split == split}))
        for split in ("train", "dev", "test")
    ]
    if any(set(left) & set(right) for index, left in enumerate(speaker_sets) for right in speaker_sets[index + 1 :]):
        raise ValueError("训练、验证、测试说话者发生交集")
    summary = PreparationSummary(
        source_dataset_version=source_summary.dataset_version,
        prepared=len(records),
        repaired_headers=repaired,
        downmixed=downmixed,
        excluded=tuple(excluded),
        training_speakers=speaker_sets[0],
        validation_speakers=speaker_sets[1],
        test_speakers=speaker_sets[2],
    )
    (output / "summary.json").write_text(summary.model_dump_json(indent=2) + "\n")
    return summary
