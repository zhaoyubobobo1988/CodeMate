import json
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from typing import Annotated, Any
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Path, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel
from starlette.types import ASGIApp, Receive, Scope, Send

from .archive import Archive, InputMode, Screenshot, SolutionResult, Turn, compact_replies
from .config import ModelEndpoint, Settings, local_profile
from .prompts import EXTRACTION_PROMPT, REVIEW_PROMPT, SOLUTION_PROMPT, SUPPLEMENT_PROMPT, solution_text
from .provider import ChatProvider, ContextLimitError, ModelError, image_message

logger = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_REQUEST_BYTES = MAX_TOTAL_BYTES + 1024 * 1024
IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}


class HealthStatus(BaseModel):
    status: str
    image_solver_configured: bool
    text_solver_configured: bool
    extractor_configured: bool


class UploadLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_REQUEST_BYTES:
                    raise HTTPException(413, "上传请求超过大小限制")
            return message

        await self.app(scope, limited_receive, send)


def create_app(
    settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    settings = settings if settings is not None else Settings()
    archive = Archive(settings.data_dir / "codemate.sqlite3")
    text_solver = settings.text_solver if settings.text_solver is not None else settings.solver

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        await run_in_threadpool(archive.initialize)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(120, connect=10),
            transport=transport,
        ) as client:
            application.state.provider = ChatProvider(client)
            yield

    application = FastAPI(title="CodeMate 笔试解题服务", version="0.1.3", lifespan=lifespan)
    application.add_middleware(UploadLimit)

    @application.get("/health", response_model=HealthStatus)
    def health(response: Response) -> HealthStatus:
        response.headers["X-CodeMate-Profiles"] = "1"
        response.headers["X-CodeMate-Context"] = "1"
        return HealthStatus(
            status="ok",
            image_solver_configured=settings.solver.configured,
            text_solver_configured=text_solver.configured,
            extractor_configured=settings.extractor.configured,
        )

    @application.post(
        "/api/solutions",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def submit(
        request: Request,
        screenshots: Annotated[list[UploadFile] | None, File(max_length=9)] = None,
        input_mode: Annotated[InputMode, Form()] = "image",
        previous_id: Annotated[UUID | None, Form()] = None,
        followup: Annotated[str | None, Form(max_length=2000)] = None,
        compact: Annotated[bool, Form()] = False,
        answer_language: Annotated[str, Form(min_length=1, max_length=40)] = "简体中文",
        instructions: Annotated[str | None, Form(max_length=2000)] = None,
        solver_id: Annotated[UUID | None, Form()] = None,
        extractor_id: Annotated[UUID | None, Form()] = None,
    ) -> StreamingResponse:
        if not screenshots and not previous_id:
            raise HTTPException(422, "新题至少需要一张截图")
        if followup and not previous_id:
            raise HTTPException(422, "追问需要指定上一轮解答")
        history = []
        if previous_id:
            history = await run_in_threadpool(archive.history, previous_id)
            if not history:
                raise HTTPException(404, "本题历史缺失或旧记录不完整，请独立解题。")
        needs_extraction = input_mode == "text" and (bool(screenshots) or any(t.images for t in history))
        solver = settings.solver if input_mode == "image" else text_solver
        extractor = settings.extractor
        try:
            if solver_id:
                solver = await run_in_threadpool(local_profile, solver_id)
            if needs_extraction and extractor_id:
                extractor = await run_in_threadpool(local_profile, extractor_id)
        except ValueError:
            raise HTTPException(422, "无法读取本机自定义模型，请在同一 Windows 用户下重新保存配置") from None
        route = [input_mode, str(solver_id), str(solver.base_url), solver.model]
        if input_mode == "text":
            route.append(str(extractor_id))
            if extractor:
                route.extend([str(extractor.base_url), extractor.model])
        source = "api:" + sha256(json.dumps(route).encode()).hexdigest()
        if history and history[-1].source != source:
            raise HTTPException(409, "本题的模型或接口已变更，请独立解题。")
        if (input_mode == "image" and not solver.vision) or (needs_extraction and not extractor.vision):
            raise HTTPException(422, "接收截图的模型必须支持图片输入")
        if not solver.configured:
            raise HTTPException(503, "请配置当前输入模式的解题模型 BASE_URL 和 MODEL")
        if needs_extraction and not extractor.configured:
            raise HTTPException(503, "文本模式需要配置视觉题干提取模型的 BASE_URL 和 MODEL")
        images = await _read_screenshots(screenshots or [])
        return StreamingResponse(
            _solve(
                request.app.state.provider, solver, extractor, archive, images, history,
                input_mode, answer_language, instructions, (followup or "").strip(), source, compact,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store"},
        )

    @application.get("/api/solutions", response_model=list[SolutionResult])
    def list_solutions(limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[SolutionResult]:
        return archive.recent(limit)

    @application.get("/api/solutions/{solution_id}", response_model=SolutionResult)
    def get_solution(solution_id: UUID) -> SolutionResult:
        result = archive.get(solution_id)
        if result is None:
            raise HTTPException(404, "找不到解题记录")
        return result

    @application.get("/api/solutions/{solution_id}/screenshots/{position}", response_class=Response)
    def get_screenshot(solution_id: UUID, position: Annotated[int, Path(ge=1)]) -> Response:
        shot = archive.screenshot(solution_id, position)
        if shot is None:
            raise HTTPException(404, "找不到截图")
        return Response(shot.content, media_type=shot.media_type, headers={"Cache-Control": "no-store"})

    return application


async def _read_screenshots(uploads: list[UploadFile]) -> list[Screenshot]:
    screenshots = []
    total_bytes = 0
    for index, upload in enumerate(uploads, start=1):
        content = await upload.read(MAX_IMAGE_BYTES + 1)
        total_bytes += len(content)
        if len(content) > MAX_IMAGE_BYTES:
            raise HTTPException(413, f"第 {index} 张截图超过 10 MiB")
        if total_bytes > MAX_TOTAL_BYTES:
            raise HTTPException(413, "所有截图合计超过 30 MiB")
        try:
            media_type = await run_in_threadpool(_image_media_type, content)
        except Image.DecompressionBombError as exc:
            raise HTTPException(413, f"第 {index} 张截图像素数过大") from exc
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
            raise HTTPException(415, f"第 {index} 张截图须为有效的 PNG、JPEG 或 WebP") from exc
        screenshots.append(Screenshot(content=content, media_type=media_type))
    return screenshots


def _image_media_type(content: bytes) -> str:
    with Image.open(BytesIO(content), formats=tuple(IMAGE_TYPES)) as image:
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise Image.DecompressionBombError("Screenshot exceeds pixel limit")
        media_type = IMAGE_TYPES[image.format]
        image.verify()
        return media_type


def _user_message(text: str, images: list[Screenshot], question: str | None) -> dict:
    if images:
        return image_message(text, images)
    if question:
        text += f"\n\n题干\n{question}"
    return {"role": "user", "content": text}


async def _solve(
    provider: ChatProvider,
    solver: ModelEndpoint,
    extractor: ModelEndpoint,
    archive: Archive,
    screenshots: list[Screenshot],
    history: list[Turn],
    input_mode: InputMode,
    answer_language: str,
    instructions: str | None,
    followup: str,
    source: str,
    compact: bool,
) -> AsyncIterator[str]:
    solution_id = uuid4()
    previous = history[-1] if history else None
    context_id = previous.context_id if previous else solution_id
    yield _event("started", id=str(solution_id), context_id=str(context_id), input_mode=input_mode)
    question = None
    stage = "extraction"
    chunks: list[str] = []
    prompt = None
    if previous:
        prompt = followup or (SUPPLEMENT_PROMPT if screenshots else REVIEW_PROMPT)
    messages = [{"role": "system", "content": SOLUTION_PROMPT}]
    try:
        extraction_text = "转录这批截图中的题面和作答材料。"
        last_question = None
        for turn in compact_replies(history) if compact else history:
            images, statement = turn.images, turn.question
            if images and input_mode == "text":
                # A switch from vision to text must not send images to a text-only solver.
                statement = await provider.extract(extractor, [
                    {"role": "system", "content": EXTRACTION_PROMPT},
                    image_message(extraction_text, images),
                ])
                images = []
            last_question = statement or last_question
            messages.append(_user_message(turn.user_text, images, statement))
            messages.append({"role": "assistant", "content": turn.answer})

        if input_mode == "text" and screenshots:
            if last_question:
                extraction_text += f"\n用补图补全题面，作答材料仅转录本轮截图中可见的内容。\n已有题干\n{last_question}"
            question = await provider.extract(extractor, [
                {"role": "system", "content": EXTRACTION_PROMPT},
                image_message(extraction_text, screenshots),
            ])
            yield _event("question", problem_statement=question)

        stage = "solution"
        text = solution_text(answer_language, instructions, prompt, screenshot_count=len(screenshots))
        messages.append(_user_message(text, screenshots if input_mode == "image" else [], question))
        async with aclosing(provider.stream(solver, messages)) as answer_stream:
            async for chunk in answer_stream:
                chunks.append(chunk)
                yield _event("delta", text=chunk)
        answer = "".join(chunks)
        if not answer.strip():
            raise ModelError("解题模型没有返回答案")
    except ModelError as exc:
        logger.warning("Solution %s failed in %s: %s", solution_id, stage, exc)
        if isinstance(exc, ContextLimitError):
            stage = "context_limit"
        yield _event("error", id=str(solution_id), stage=stage, message=str(exc))
        return

    result = SolutionResult(
        id=solution_id,
        context_id=context_id,
        previous_id=previous.id if previous else None,
        input_mode=input_mode,
        problem_statement=question,
        answer=answer,
        created_at=datetime.now(timezone.utc),
        screenshot_count=len(screenshots),
    )
    try:
        await run_in_threadpool(archive.save, result, screenshots, prompt, user_text=text, source=source)
    except sqlite3.Error:
        logger.exception("Could not archive solution %s", solution_id)
        yield _event("error", id=str(solution_id), stage="archive", message="解答已生成，保存失败")
        return
    yield _event("done", id=str(solution_id), context_id=str(context_id),
                 rounds=len(history)+1, images=sum(t.image_count for t in history) + len(screenshots),
                 compacted=compact)


def _event(event: str, **data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


app = create_app()
