from typing import Annotated

from fastapi import FastAPI, File, Form, Response, UploadFile

from shenban.api.models import ModelChoice
from shenban.api.service import SpeechService
from shenban.asr.contracts import ASRResponse


def create_app(service: SpeechService) -> FastAPI:
    app = FastAPI(title="声伴本地研究接口", version="0.1.0", docs_url=None, redoc_url=None, max_body_size=1_100_000)

    @app.post("/v1/asr/dysarthria/transcribe", response_model=ASRResponse)
    def transcribe(
        audio: Annotated[UploadFile, File()],
        response: Response,
        model: Annotated[ModelChoice, Form()] = "adapted",
    ) -> ASRResponse:
        try:
            result = service.transcribe(audio.file.read(1_100_001), model)
        finally:
            audio.file.close()
        response.status_code = result.status_code
        return result.response

    return app
