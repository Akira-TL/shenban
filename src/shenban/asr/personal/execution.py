from collections.abc import Iterator
from pathlib import Path

import torch
from peft import PeftModel

from shenban.asr.metrics import CharacterScore, aggregate_scores, character_errors, normalize_text
from shenban.asr.personal.contracts import PERSONAL_WINDOW_MS, PairedScore, PersonalPhase, PersonalResult, PersonalRun
from shenban.asr.personal.files import RunAudio, publish
from shenban.asr.personal.training import train
from shenban.asr.runtime import WhisperRuntime
from shenban.preparation import prepare_audio


def score_recordings(runtime: WhisperRuntime, recordings: tuple[RunAudio, ...]) -> Iterator[CharacterScore]:
    for recording in recordings:
        (prediction,) = runtime.transcribe([recording.path]).texts
        yield character_errors(recording.sample.reference, prediction)


def paired_score(runtime: WhisperRuntime, adapter: PeftModel, recordings: tuple[RunAudio, ...]) -> PairedScore:
    with adapter.disable_adapter():
        before = aggregate_scores(score_recordings(runtime, recordings))
    after = aggregate_scores(score_recordings(runtime, recordings))
    sample_ids = tuple(recording.sample.sample_id for recording in recordings)
    return PairedScore(before=before, after=after, sample_ids=sample_ids)


def execute(directory: Path, request: PersonalRun, recordings: tuple[RunAudio, ...]) -> None:
    torch.set_num_threads(request.thread_count)
    publish(directory, "phase.json", PersonalPhase(phase="modeling"))
    runtime = WhisperRuntime(request.model, device=request.device)
    maximum = min(runtime.processor.feature_extractor.n_samples, PERSONAL_WINDOW_MS * 16)
    for recording in recordings:
        audio = prepare_audio(recording.path.read_bytes())
        if audio.sample_rate != 16000 or len(audio.signal) > maximum:
            raise ValueError("录音超出模型的采样率或长度约定")
        if not normalize_text(recording.sample.reference):
            raise ValueError("规范化后的参考文本不能为空")

    completed = train(directory, runtime, request, recordings)
    publish(directory, "phase.json", PersonalPhase(phase="validating"))
    adapter = PeftModel.from_pretrained(
        runtime.model, str(directory / "adapter"), is_trainable=False, local_files_only=True
    )
    adapter.eval()
    validation = tuple(recording for recording in recordings if recording.sample.split == "validation")
    test = tuple(recording for recording in recordings if recording.sample.split == "test")
    result = PersonalResult(
        optimizer_steps=completed,
        validation=paired_score(runtime, adapter, validation),
        test=paired_score(runtime, adapter, test),
    )
    publish(directory, "result.json", result)
