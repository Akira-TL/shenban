from html import escape

from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.responses import HTMLResponse
from starlette.types import Message, Receive, Scope, Send

from shenban.asr.contracts import ASRResponse

_STYLE = """
:root { color-scheme: light; font-family: system-ui, "PingFang SC", "Microsoft YaHei", sans-serif; }
* { box-sizing: border-box; }
body { margin: 0; background: #f6f5ef; color: #243a32; font-size: 18px; line-height: 1.75; }
main { width: min(100% - 2rem, 46rem); margin: 0 auto; padding: 2.5rem 0 2rem; }
h1, h2, p { margin: 0; }
h1 { margin: .6rem 0 1rem; font-size: clamp(1.9rem, 6vw, 2.7rem); line-height: 1.35; }
h2 { font-size: 1.35rem; line-height: 1.5; }
p + p { margin-top: .75rem; }
header { margin-bottom: 1.75rem; }
.brand { font-weight: 700; letter-spacing: .14em; color: #35634e; }
.intro { color: #45594f; }
.card { margin-top: 1.25rem; padding: 1.5rem; background: #fff; border: 1px solid #cdd8cf; border-radius: 1rem; }
.card > p { margin-top: .75rem; }
.result { border: 2px solid #397253; }
.notice { background: #fff8ee; border-color: #ab7232; }
.badge { display: inline-block; margin-bottom: .65rem; padding: .1rem .65rem; border-radius: .5rem; }
.badge { background: #e6f0e8; color: #264c36; font-size: 1rem; font-weight: 700; }
.transcript { margin: 1rem 0; font-size: 1.6rem; font-weight: 600; white-space: pre-wrap; overflow-wrap: anywhere; }
.message { white-space: pre-wrap; overflow-wrap: anywhere; }
.muted, .help { color: #516158; font-size: 1rem; }
.timing { margin-top: 1rem; padding-top: .75rem; border-top: 1px solid #dbe3dc; font-size: 1rem; }
form { margin-top: 1.25rem; }
.field { margin-bottom: 1.25rem; }
label { display: block; margin-bottom: .4rem; font-weight: 650; }
input, select, button { font: inherit; max-width: 100%; }
input, select { width: 100%; min-height: 3rem; border: 1px solid #708579; border-radius: .5rem; }
input, select { padding: .55rem .7rem; color: #243a32; background: #fff; }
input[type="file"] { font-size: 1rem; }
input::file-selector-button { margin-right: .6rem; padding: .45rem .6rem; font: inherit; cursor: pointer; }
.help { display: block; margin-top: .5rem; }
button { min-height: 3.25rem; padding: .7rem 1.25rem; border: 2px solid #28573f; border-radius: .6rem; }
button { background: #28573f; color: #fff; font-weight: 650; cursor: pointer; }
button:hover { background: #1b402e; }
.secondary { background: #fff; color: #28573f; }
.secondary:hover { background: #edf3ee; }
a:focus-visible, input:focus-visible, select:focus-visible, button:focus-visible {
  outline: 3px solid #945514; outline-offset: 4px;
}
.skip { position: absolute; top: .5rem; left: 1rem; padding: .5rem 1rem; background: #fff; color: #243a32; }
.skip { transform: translateY(-180%); }
.skip:focus { transform: translateY(0); }
footer { margin-top: 1.5rem; padding: 0 .25rem; }
@media (max-width: 480px) {
  main { padding-top: 1.5rem; }
  .card { padding: 1.1rem; }
  button { width: 100%; }
}
"""


def _model_choice(field_id: str, selected: str = "adapted") -> str:
    identifier = escape(field_id)
    adapted = " selected" if selected != "baseline" else ""
    baseline = " selected" if selected == "baseline" else ""
    return f"""
<div class="field">
  <label for="{identifier}">识别版本</label>
  <select id="{identifier}" name="model">
    <option value="adapted"{adapted}>当前版本（默认）</option>
    <option value="baseline"{baseline}>原始版本（供对照）</option>
  </select>
</div>
"""


def _render_result(result: ASRResponse) -> str:
    latency = escape(f"{result.latency_ms / 1000:.2f}")
    version = "原始对照版本" if result.model_version.startswith("openai/whisper-small@") else "当前版本"
    if result.model_version == "unavailable":
        version = "本次未取得可用的识别结果"
    if result.decision == "unavailable" or not result.transcript_candidates:
        reason = escape(result.failure_reason or "这次没有识别出文字，请重新选择录音后再试。")
        content = f"""
  <h2 id="result-heading">这次没有识别出文字</h2>
  <p class="message">{reason}</p>
  <p class="muted">目前没有可供核对的文字。可以重新选择录音，或稍后再试。</p>
"""
    else:
        transcript = escape(result.transcript_candidates[0].text)
        content = f"""
  <span class="badge">待核对</span>
  <h2 id="result-heading">识别出的文字</h2>
  <p class="transcript">{transcript}</p>
  <p>请本人或照护者核对，看看文字是否符合原意。识别结果可能有误。</p>
  <p class="muted">本页仅展示待核对文字，不记录确认，也不会自动播报。</p>
"""
    return f"""
<section class="card result" aria-labelledby="result-heading">
{content}
  <p class="muted">{version}</p>
  <p class="timing">本次识别耗时：{latency} 秒</p>
</section>
"""


def render_page(result: ASRResponse | None = None, error: str | None = None) -> str:
    result_html = _render_result(result) if result is not None else ""
    selected = "baseline" if result and result.model_version.startswith("openai/whisper-small@") else "adapted"
    error_html = ""
    if error:
        error_html = f"""
<section class="card notice" role="alert" aria-labelledby="error-heading">
  <h2 id="error-heading">这次未能完成识别</h2>
  <p class="message">{escape(error)}</p>
  <p class="muted">可以检查录音后重试，或稍后再试。</p>
</section>
"""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="no-referrer">
  <title>声伴 · 短句识别试用</title>
  <style>{_STYLE}</style>
</head>
<body>
<a class="skip" href="#main">跳到主要内容</a>
<main id="main" tabindex="-1">
  <header>
    <p class="brand">声伴 · 短句试用</p>
    <h1>把想说的话，试着变成文字</h1>
    <p class="intro">可以先试一句“我想喝水”“我想休息”或“请帮帮我”。
      上传自己的短录音，再核对识别出的文字。</p>
    <p class="muted">这些句子只是试用建议，日常表达的识别效果需要结合你的实际录音核对。</p>
  </header>
  {error_html}
  {result_html}
  <section class="card" aria-labelledby="upload-heading">
    <h2 id="upload-heading">上传一段自己的录音</h2>
    <p>选一段不超过 30 秒的录音。按自己舒服的方式说话即可。</p>
    <form method="post" action="/demo/transcribe" enctype="multipart/form-data">
      <div class="field">
        <label for="audio">选择录音文件</label>
        <input id="audio" name="audio" type="file" accept=".wav,audio/wav" required
          aria-describedby="audio-help">
        <span id="audio-help" class="help">目前仅支持 WAV 文件：16 kHz（每秒 16000 次采样）、
          单声道、16 位 PCM，最长 30 秒。</span>
      </div>
      {_model_choice("upload-model", selected)}
      <button type="submit">识别这段录音</button>
      <p class="help">一般试用保留默认版本即可。提交后请等页面返回结果。</p>
    </form>
  </section>
  <section class="card" aria-labelledby="example-heading">
    <h2 id="example-heading">还没有合适的录音？</h2>
    <p id="example-help">可以先用一段内置真实录音体验操作流程。
      内置录音仅作流程演示，不是日常表达评测。</p>
    <form method="post" action="/demo/example" aria-describedby="example-help">
      {_model_choice("example-model", selected)}
      <button class="secondary" type="submit">试用内置真实录音</button>
    </form>
  </section>
  <footer>
    <p class="muted">你的录音仅在本机处理。处理结束后会删除上传产生的临时文件，录音不用于训练。</p>
  </footer>
</main>
</body>
</html>
"""


class DemoFastAPI(FastAPI):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/demo/"):
            await super().__call__(scope, receive, send)
            return
        replaced = False

        async def display_error(message: Message) -> None:
            nonlocal replaced
            if replaced:
                return
            if message["type"] == "http.response.start":
                status = message["status"]
                content_type = Headers(raw=message["headers"]).get("content-type", "")
                if status in (400, 413, 422) and "text/html" not in content_type:
                    replaced = True
                    text = "录音或识别版本未填写正确，请重新选择后提交。"
                    if status == 413:
                        text = "录音文件过大，请选择不超过30秒的短录音。"
                    await HTMLResponse(render_page(error=text), status_code=status)(scope, receive, send)
                    return
            await send(message)

        await super().__call__(scope, receive, display_error)
