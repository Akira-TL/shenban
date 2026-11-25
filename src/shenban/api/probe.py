import argparse
import io
import time
import wave
from pathlib import Path
from urllib.parse import urlparse

import httpx

from shenban.api.app import example_audio
from shenban.api.models import ModelChoice
from shenban.asr.contracts import ASRResponse
from shenban.records import Record


class ProbeCase(Record):
    name: str
    status_code: int
    http_elapsed_ms: float
    result: ASRResponse | None


class ProbeReport(Record):
    purpose: str = "noncommercial_research"
    recording_id: str = "DM0017_0095"
    observations: tuple[ProbeCase, ...]
    demo_page_passed: bool
    temporary_audio_remaining: int


def request_case(
    client: httpx.Client, name: str, payload: bytes, model: ModelChoice, expected_status: int
) -> ProbeCase:
    started = time.perf_counter()
    response = client.post(
        "/v1/asr/dysarthria/transcribe",
        files={"audio": ("probe.wav", payload, "audio/wav")},
        data={"model": model},
    )
    elapsed = (time.perf_counter() - started) * 1000
    if response.status_code != expected_status:
        raise RuntimeError(f"{name}: HTTP {response.status_code}，预期 {expected_status}")
    result = ASRResponse.model_validate_json(response.text) if expected_status != 413 else None
    return ProbeCase(name=name, status_code=response.status_code, http_elapsed_ms=elapsed, result=result)


class Arguments(argparse.Namespace):
    url: str
    output: Path


def main() -> None:
    parser = argparse.ArgumentParser(description="真实本地接口验证，不更新模型参数")
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--output", type=Path, default=Path("outputs/api-smoke-v1/report.json"))
    args = parser.parse_args(namespace=Arguments())
    if urlparse(args.url).hostname != "127.0.0.1":
        raise ValueError("研究接口验证仅向本机127.0.0.1发送录音")
    payload = example_audio()
    observations: list[ProbeCase] = []
    with httpx.Client(base_url=args.url, timeout=120, trust_env=False) as client:
        for model in ("baseline", "adapted"):
            case = request_case(client, model, payload, model, 200)
            result = case.result
            if result is None or result.decision != "needs_confirmation":
                raise RuntimeError("真实模型没有返回待确认候选")
            if result.transcript_candidates[0].text != "打开后一集":
                raise RuntimeError("真实录音的识别输出与该样本参考文本不符，请检查记录")
            if model == "adapted" and "checkpoint-660" not in result.model_version:
                raise RuntimeError("接口未使用既定最佳验证权重")
            observations.append(case)
        observations.append(request_case(client, "invalid_audio", b"invalid", "adapted", 400))
        stream = io.BytesIO()
        with wave.open(stream, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b"\0" * 3200)
        observations.append(request_case(client, "silence", stream.getvalue(), "adapted", 200))
        observations.append(request_case(client, "oversized", b"\0" * 1_100_001, "adapted", 413))
        for case in observations[2:4]:
            if case.result is None or case.result.decision != "unavailable":
                raise RuntimeError("无效录音或数字静音被错误返回为可确认候选")
        page = client.post("/demo/example", data={"model": "adapted"})
        page_passed = page.status_code == 200 and "待核对" in page.text and "打开后一集" in page.text
        if not page_passed:
            raise RuntimeError("中文示例页面未展示实际识别结果")
    remaining = len(list(Path("outputs/api-tmp").glob("*/input.wav")))
    if remaining:
        raise RuntimeError("请求结束后仍有未清理的上传录音")
    report = ProbeReport(
        observations=tuple(observations), demo_page_passed=page_passed, temporary_audio_remaining=remaining
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report.model_dump_json(indent=2) + "\n")
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
