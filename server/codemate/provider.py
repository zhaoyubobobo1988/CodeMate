import base64
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .archive import Screenshot
from .config import ModelEndpoint

Messages = list[dict[str, Any]]


class ModelError(Exception):
    """A model request failed or its response did not match the API contract."""


class ContextLimitError(ModelError):
    """The provider rejected a request that exceeded its context window."""


def image_message(text: str, screenshots: list[Screenshot]) -> dict[str, Any]:
    parts = [{"type": "text", "text": text}]
    for screenshot in screenshots:
        encoded = base64.b64encode(screenshot.content).decode("ascii")
        parts.append({
            "type": "image_url",
            "image_url": {"url": f"data:{screenshot.media_type};base64,{encoded}"},
        })
    return {"role": "user", "content": parts}


class ChatProvider:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def extract(self, endpoint: ModelEndpoint, messages: Messages) -> str:
        try:
            response = await self.client.post(
                self._url(endpoint),
                headers=self._headers(endpoint),
                json={**endpoint.extra_body, "model": endpoint.model, "messages": messages, "stream": False},
            )
            response.raise_for_status()
            choice = response.json()["choices"][0]
            content = choice["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ModelError("题干提取模型没有返回题干")
            if choice.get("finish_reason") not in (None, "stop"):
                raise ModelError("题干提取模型未完整返回")
            return content.strip()
        except httpx.HTTPStatusError as exc:
            raise ModelError(f"模型服务返回 HTTP {exc.response.status_code}") from exc
        except httpx.RequestError as exc:
            raise ModelError("题干提取请求连接失败或超时") from exc
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            raise ModelError("题干提取模型返回了无效的 Chat Completions 数据") from exc

    async def stream(self, endpoint: ModelEndpoint, messages: Messages) -> AsyncIterator[str]:
        completed = False
        try:
            async with self.client.stream(
                "POST",
                self._url(endpoint),
                headers={**self._headers(endpoint), "Accept": "text/event-stream"},
                json={**endpoint.extra_body, "model": endpoint.model, "messages": messages, "stream": True},
            ) as response:
                if response.status_code in (400, 413):
                    error_body = (await response.aread()).lower()
                    if response.status_code == 413 or any(marker in error_body for marker in
                            (b"context_length_exceeded", b"context_window_exceeded", b"maximum context length")):
                        raise ContextLimitError("模型无法接收这么长的上下文，完整记录仍保存在本机。")
                response.raise_for_status()
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    raise ModelError("解题模型未返回 SSE 流")
                async for frame in _sse_frames(response.aiter_lines()):
                    if frame == "[DONE]":
                        return
                    packet = json.loads(frame)
                    if packet.get("error"):
                        raise ModelError("解题模型在流式响应中返回错误")
                    choices = packet["choices"]
                    if not choices:
                        continue
                    choice = choices[0]
                    content = choice["delta"].get("content")
                    if content is not None:
                        if not isinstance(content, str):
                            raise ModelError("解题模型返回了无效的文本片段")
                        if content:
                            yield content
                    reason = choice.get("finish_reason")
                    if reason not in (None, "stop"):
                        raise ModelError("解题模型未完整返回")
                    completed |= reason == "stop"
        except httpx.HTTPStatusError as exc:
            raise ModelError(f"模型服务返回 HTTP {exc.response.status_code}") from exc
        except httpx.RequestError as exc:
            raise ModelError("解题请求连接失败或超时") from exc
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            raise ModelError("解题模型返回了无效的流式数据") from exc
        if not completed:
            raise ModelError("解题流在结束标记前断开")

    @staticmethod
    def _url(endpoint: ModelEndpoint) -> str:
        return f"{str(endpoint.base_url).rstrip('/')}/chat/completions"

    @staticmethod
    def _headers(endpoint: ModelEndpoint) -> dict[str, str]:
        if endpoint.api_key is None:
            return endpoint.headers
        return {**endpoint.headers, "Authorization": f"Bearer {endpoint.api_key.get_secret_value()}"}


async def _sse_frames(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    parts: list[str] = []
    async for line in lines:
        if line.startswith("data:"):
            parts.append(line.removeprefix("data:").lstrip(" "))
        elif not line and parts:
            yield "\n".join(parts)
            parts.clear()
    if parts:
        yield "\n".join(parts)
