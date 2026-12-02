from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from shenban.asr.contracts import ASRResponse
from shenban.asr.personal.inference import PersonalInferenceTarget
from shenban.records import Record

ModelChoice = Literal["adapted", "baseline"]


class Recognition(Record):
    text: str
    model_version: str


class Recognizer(Protocol):
    def recognize(self, path: Path, model: ModelChoice) -> Recognition: ...


@runtime_checkable
class PersonalRecognizer(Recognizer, Protocol):
    def recognize_personal(self, path: Path, target: PersonalInferenceTarget) -> Recognition: ...


class ServiceResult(Record):
    status_code: int
    response: ASRResponse
