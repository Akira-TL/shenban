from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from shenban.api.page import render_page


def mount_web(
    app: FastAPI,
    example_audio: Callable[[], bytes],
    *,
    frontend_dist: Path | None = None,
    include_research: bool = False,
) -> None:
    directory = (
        frontend_dist if frontend_dist is not None else Path(__file__).resolve().parents[3] / "frontend" / "dist"
    )
    index = directory / "index.html"
    assets = directory / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/review", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/show", response_class=HTMLResponse, include_in_schema=False)
    def frontend() -> Response:
        if index.is_file():
            return FileResponse(index, media_type="text/html")
        if include_research:
            return HTMLResponse(render_page())
        raise HTTPException(status_code=503, detail="产品表达页面尚未构建")

    @app.get("/account", response_class=HTMLResponse, include_in_schema=False)
    def account() -> Response:
        document = directory / "account.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="账号页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/parent", response_class=HTMLResponse, include_in_schema=False)
    def parent_overview() -> Response:
        document = directory / "pages" / "parent-overview" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="家长首页尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/parent/trends", response_class=HTMLResponse, include_in_schema=False)
    def parent_trends() -> Response:
        document = directory / "pages" / "parent-trends" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="成长趋势页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/parent/analysis", response_class=HTMLResponse, include_in_schema=False)
    def parent_analysis() -> Response:
        document = directory / "pages" / "parent-analysis" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="音节分析页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/parent/reports", response_class=HTMLResponse, include_in_schema=False)
    def parent_reports() -> Response:
        document = directory / "pages" / "parent-reports" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="成长报告页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/parent/me", response_class=HTMLResponse, include_in_schema=False)
    def guardian_home() -> Response:
        document = directory / "pages" / "guardian-home" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="家长管理页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/parent/training", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/therapist/plans", response_class=HTMLResponse, include_in_schema=False)
    def plan_page() -> Response:
        document = directory / "pages" / "plans" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="训练计划页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/training", response_class=HTMLResponse, include_in_schema=False)
    def training_center() -> Response:
        document = directory / "pages" / "training-center" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="训练中心尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/training/initials", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/finals", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/syllables", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/words", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/sentences", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/scenarios", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/scenario", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/feedback", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/training/complete", response_class=HTMLResponse, include_in_schema=False)
    def practice() -> Response:
        document = directory / "pages" / "practice" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="训练练习页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/companion", response_class=HTMLResponse, include_in_schema=False)
    def companion() -> Response:
        document = directory / "pages" / "companion" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="伙伴页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    reward_pages = {
        "/companion/outfit": "rewards-outfit",
        "/companion/shop": "rewards-shop",
        "/companion/preview": "rewards-preview",
        "/companion/badges": "rewards-badges",
        "/companion/badges/detail": "rewards-badge",
    }

    @app.get("/companion/outfit", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/companion/shop", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/companion/preview", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/companion/badges", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/companion/badges/detail", response_class=HTMLResponse, include_in_schema=False)
    def reward_page(request: Request) -> Response:
        document = directory / "pages" / reward_pages[request.url.path] / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="成长页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/personal-voice", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/personal-voice/capture", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/personal-voice/review", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/personal-voice/selection", response_class=HTMLResponse, include_in_schema=False)
    def personal_voice_page(request: Request) -> Response:
        mode = request.url.path.removeprefix("/personal-voice").lstrip("/") or "intro"
        document = directory / "pages" / f"personal-voice-{mode}" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="个人声线页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/device-search", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/device-management", response_class=HTMLResponse, include_in_schema=False)
    def device_page(request: Request) -> Response:
        document = directory / "pages" / request.url.path.removeprefix("/") / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="设备页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/parent/messages", response_class=HTMLResponse, include_in_schema=False)
    def parent_messages() -> Response:
        document = directory / "pages" / "parent-messages" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="消息页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/therapist", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/therapist/children", response_class=HTMLResponse, include_in_schema=False)
    def therapist_page() -> Response:
        document = directory / "pages" / "therapist" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="康复师工作区尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/therapist/assessments", response_class=HTMLResponse, include_in_schema=False)
    def therapist_assessments() -> Response:
        document = directory / "pages" / "therapist-assessments" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="评估任务页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/therapist/assessments/task", response_class=HTMLResponse, include_in_schema=False)
    def therapist_assessment_task() -> Response:
        document = directory / "pages" / "therapist-assessment-task" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="单项评估页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/therapist/reports", response_class=HTMLResponse, include_in_schema=False)
    def therapist_reports() -> Response:
        document = directory / "pages" / "therapist-report" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="评估报告页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/therapist/samples", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/therapist/annotations", response_class=HTMLResponse, include_in_schema=False)
    def therapist_samples(request: Request) -> Response:
        mode = "annotations" if request.url.path == "/therapist/annotations" else "analysis"
        document = directory / "pages" / f"therapist-samples-{mode}" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="语音样本页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    collaboration_pages = {
        "/collaboration": "collaboration-overview",
        "/collaboration/children": "collaboration-children",
        "/collaboration/trends": "collaboration-trends",
        "/collaboration/batches": "collaboration-batches",
        "/collaboration/tasks": "collaboration-tasks",
        "/collaboration/notifications": "collaboration-notifications",
    }

    @app.get("/collaboration", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/collaboration/children", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/collaboration/trends", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/collaboration/batches", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/collaboration/tasks", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/collaboration/notifications", response_class=HTMLResponse, include_in_schema=False)
    def collaboration(request: Request) -> Response:
        page = collaboration_pages[request.url.path]
        document = directory / "pages" / page / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="协同页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    operations_pages = {
        "/ops": "ops-models-overview",
        "/ops/model-versions": "ops-models-versions",
        "/ops/releases": "ops-releases",
        "/ops/monitoring": "ops-monitoring-service",
        "/ops/logs": "ops-monitoring-logs",
        "/ops/datasets": "ops-datasets",
        "/ops/training": "ops-training",
    }

    @app.get("/ops", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/ops/model-versions", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/ops/releases", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/ops/monitoring", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/ops/logs", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/ops/datasets", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/ops/training", response_class=HTMLResponse, include_in_schema=False)
    def operations_page(request: Request) -> Response:
        document = directory / "pages" / operations_pages[request.url.path] / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="运营页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/invitations/accept", response_class=HTMLResponse, include_in_schema=False)
    def invitation_acceptance() -> Response:
        document = directory / "invitation-acceptance.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="邀请接受页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/onboarding", response_class=HTMLResponse, include_in_schema=False)
    def onboarding() -> Response:
        document = directory / "onboarding.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="引导页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/children", response_class=HTMLResponse, include_in_schema=False)
    def children() -> Response:
        document = directory / "children.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="孩子管理页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/expression-records", response_class=HTMLResponse, include_in_schema=False)
    def expression_records() -> Response:
        document = directory / "expression-records.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="表达记录页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/recognition-collection", response_class=HTMLResponse, include_in_schema=False)
    def recognition_collection() -> Response:
        document = directory / "recognition-collection.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="语音采集页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/recognition-profile", response_class=HTMLResponse, include_in_schema=False)
    def recognition_profile() -> Response:
        document = directory / "pages" / "recognition-profile" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="语音档案页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/team", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/ops/members", response_class=HTMLResponse, include_in_schema=False)
    def team() -> Response:
        document = directory / "team.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="成员页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/family", response_class=HTMLResponse, include_in_schema=False)
    def family() -> Response:
        document = directory / "family.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="家庭授权页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    @app.get("/books", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/books/read", response_class=HTMLResponse, include_in_schema=False)
    def books() -> Response:
        document = directory / "pages" / "reading" / "index.html"
        if not document.is_file():
            raise HTTPException(status_code=503, detail="绘本页面尚未构建，请先运行前端构建")
        return FileResponse(document, media_type="text/html", headers={"Cache-Control": "no-store"})

    if include_research:

        @app.get("/research", response_class=HTMLResponse, include_in_schema=False)
        def research() -> str:
            return render_page()

        @app.get("/demo/example.wav", include_in_schema=False)
        def sample() -> Response:
            try:
                payload = example_audio()
            except (OSError, ValueError, StopIteration):
                raise HTTPException(status_code=503, detail="本机研究示例不可用，可以上传自己的录音试用。") from None
            return Response(payload, media_type="audio/wav", headers={"Cache-Control": "no-store"})
