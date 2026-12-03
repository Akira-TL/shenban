import argparse
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, Response, UploadFile
from fastapi.openapi.models import OpenAPI
from fastapi.responses import HTMLResponse
from starlette.types import Receive, Scope, Send

from shenban.api.audio import MAX_UPLOAD_BYTES
from shenban.api.models import ModelChoice, ServiceResult
from shenban.api.page import render_page
from shenban.api.service import SpeechService
from shenban.asr.contracts import ASRResponse
from shenban.asr.data import load_selection, load_split
from shenban.product.app import mount_product
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.web.application import ShenbanFastAPI
from shenban.web.routes import mount_web


def example_audio() -> bytes:
    data = load_selection()
    sample = next(item for item in load_split(data, "train") if item.sample_id == "DM0017_0095")
    return (data.manifest.parent / sample.audio_path).read_bytes()


class ProductFastAPI(ShenbanFastAPI):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/demo/"):
            await Response(status_code=404)(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


def mount_research_api(app: FastAPI, service: SpeechService) -> None:
    def read_upload(audio: UploadFile, model: ModelChoice) -> ServiceResult:
        try:
            return service.transcribe(audio.file.read(MAX_UPLOAD_BYTES + 1), model)
        finally:
            audio.file.close()

    @app.post(
        "/v1/asr/dysarthria/transcribe",
        response_model=ASRResponse,
        responses={
            400: {"model": ASRResponse, "description": "录音格式、内容或时长无效"},
            503: {"model": ASRResponse, "description": "识别模型或本机资源不可用"},
        },
    )
    def transcribe(
        audio: Annotated[UploadFile, File()],
        response: Response,
        model: Annotated[ModelChoice, Form()] = "adapted",
    ) -> ASRResponse:
        result = read_upload(audio, model)
        response.status_code = result.status_code
        return result.response

    @app.post("/demo/transcribe", response_class=HTMLResponse, include_in_schema=False)
    def upload_demo(
        audio: Annotated[UploadFile, File()], model: Annotated[ModelChoice, Form()] = "adapted"
    ) -> HTMLResponse:
        result = read_upload(audio, model)
        return HTMLResponse(render_page(result.response), status_code=result.status_code)

    @app.post("/demo/example", response_class=HTMLResponse, include_in_schema=False)
    def example_demo(model: Annotated[ModelChoice, Form()] = "adapted") -> HTMLResponse:
        try:
            payload = example_audio()
        except (OSError, ValueError, StopIteration):
            return HTMLResponse(render_page(error="本机研究示例不可用，可以上传自己的录音试用。"), status_code=503)
        result = service.transcribe(payload, model)
        return HTMLResponse(render_page(result.response), status_code=result.status_code)


def create_app(
    service: SpeechService | None = None,
    *,
    mode: Literal["research", "product"] = "research",
    frontend_dist: Path | None = None,
    product_settings: ProductSettings | None = None,
    product_clock: Clock = utc_now,
) -> FastAPI:
    if service is None:
        from shenban.api.backend import WhisperRecognizer

        service = SpeechService(WhisperRecognizer(), Path("outputs/api-tmp"))
    research = mode == "research"
    application = ShenbanFastAPI if research else ProductFastAPI
    app = application(
        title="声伴本地研究接口" if research else "声伴产品接口",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        max_body_size=MAX_UPLOAD_BYTES,
        form_limits={"max_files": 1, "max_fields": 2, "max_part_size": 1024},
    )

    @app.get("/health", include_in_schema=False)
    def health() -> str:
        return "ok"

    if research:
        mount_research_api(app, service)
    mount_product(
        app,
        product_settings or ProductSettings.from_environment(),
        product_clock,
        engine=service.transcribe,
        personal_engine=service.transcribe_personal if service.supports_personal else None,
    )
    mount_web(app, example_audio, frontend_dist=frontend_dist, include_research=research)
    return app


class Arguments(argparse.Namespace):
    export_openapi: Path


def main() -> None:
    parser = argparse.ArgumentParser(description="导出本地识别接口结构，不运行推理")
    parser.add_argument("--export-openapi", type=Path, default=Path("docs/openapi/asr.json"))
    args = parser.parse_args(namespace=Arguments())
    schema = OpenAPI.model_validate(create_app(mode="research").openapi())
    args.export_openapi.parent.mkdir(parents=True, exist_ok=True)
    args.export_openapi.write_text(schema.model_dump_json(by_alias=True, exclude_none=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
