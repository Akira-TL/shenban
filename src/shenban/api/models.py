from pathlib import Path
from typing import Literal, Protocol

from shenban.asr.contracts import ASRResponse
from shenban.records import Record

ModelChoice = Literal["adapted", "baseline"]


class Recognition(Record):
    text: str
    model_version: str


class Recognizer(Protocol):
    def recognize(self, path: Path, model: ModelChoice) -> Recognition: ...


class ServiceResult(Record):
    status_code: int
    response: ASRResponse
