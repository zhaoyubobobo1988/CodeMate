"""Private JSON-lines bridge for one desktop client. Never expose login over HTTP."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from base64 import b64decode, b64encode
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from .archive import Archive, Screenshot, SolutionResult, compact_replies
from .config import Settings, desktop_dir
from .prompts import REVIEW_PROMPT, SOLUTION_PROMPT, SUPPLEMENT_PROMPT, solution_text

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
INSTALL = "请安装或更新本机 Codex，用 ChatGPT 登录后重新检测。"
LOGIN = "没有检测到 ChatGPT 登录。请在本机 Codex 选择用 ChatGPT 登录，再点重新检测。"
NO_CONTEXT = "本题的 Codex 会话已结束，历史不完整或账号、模型已变更。请独立解题。"


class CodexError(Exception):
    pass


class CodexLimitError(CodexError):
    pass


def executable() -> str:
    binary = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not binary and sys.platform == "darwin":
        # Finder doesn't inherit the PATH set by a user's shell.
        for apps in (Path("/Applications"), Path.home() / "Applications"):
            for bundled in ("Codex.app/Contents/Resources/codex",
                            "ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"):
                if binary := shutil.which(str(apps / bundled)):
                    return binary
        binary = shutil.which("codex", path=f"{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin")
    if not binary and os.name == "nt":
        # Explorer-launched applications may not inherit the desktop app's PATH.
        package = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
            capture_output=True, creationflags=HIDDEN, text=True,
        ).stdout.strip()
        desktop = Path(package) / "app/resources/codex.exe"
        if package and desktop.is_file():
            return str(desktop)
        binary = shutil.which("codex.cmd")
    if not binary:
        raise CodexError(INSTALL)
    return binary


def emit(event, **data):
    sys.stdout.buffer.write(json.dumps({"event": event, **data}).encode() + b"\n")
    sys.stdout.buffer.flush()


class Codex:
    def __init__(self, archive: Archive):
        self.archive = archive
        self.process = None
        self.request_id = 0
        self.thread = None
        self.last = None
        self.account = ""
        self.compacted = False

    def close(self):
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
            self.process = None
        self.thread = self.last = None
        self.compacted = False

    def connect(self):
        if self.process is None:
            workspace = desktop_dir() / "codex-workspace"
            workspace.mkdir(parents=True, exist_ok=True)
            args = [executable(), "app-server", "--forced-login-method", "chatgpt", "--listen", "stdio://",
                    "-c", "mcp_servers={}", "-c", 'web_search="disabled"']
            for feature in ("apps", "plugins", "hooks", "shell_tool", "memories", "multi_agent"):
                args += ["-c", f"features.{feature}=false"]
            self.process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=workspace, creationflags=HIDDEN,
            )
            self.call("initialize", {"clientInfo": {"name": "codemate", "title": "CodeMate", "version": "0.1.3"}})
            self.send({"method": "initialized", "params": {}})
        account = self.call("account/read", {"refreshToken": False}).get("account")
        if not account or account["type"] != "chatgpt":
            raise CodexError(LOGIN)
        self.account = sha256(account.get("email", "").encode()).hexdigest()

    def send(self, data):
        self.process.stdin.write(json.dumps(data, ensure_ascii=False).encode() + b"\n")
        self.process.stdin.flush()

    def messages(self):
        for line in self.process.stdout:
            message = json.loads(line)
            if "method" in message and "id" in message:
                # No tools, permissions, or interactive challenges are delegated by CodeMate.
                self.send({"id": message["id"], "error": {"code": -32601, "message": "Unsupported request"}})
            else:
                yield message
        raise CodexError("Codex 连接已断开。" + INSTALL)

    def call(self, method, params):
        self.request_id += 1
        self.send({"method": method, "params": params, "id": self.request_id})
        for message in self.messages():
            if message.get("id") != self.request_id:
                continue
            if "error" in message:
                if method == "thread/inject_items":
                    raise CodexError("Codex 无法恢复完整历史，未发送追问。请检查版本和本题长度。")
                raise CodexError(f"Codex 调用 {method} 失败。请检查模型权限和 Codex 版本。")
            return message["result"]

    def catalog(self):
        self.connect()
        models = []
        default = ""
        cursor = None
        while True:
            page = self.call("model/list", {"includeHidden": False, "limit": 100, "cursor": cursor})
            for item in page["data"]:
                if "image" in item.get("inputModalities", []):
                    models.append(item["model"])
                    if item["isDefault"]:
                        default = item["model"]
            cursor = page.get("nextCursor")
            if not cursor:
                break
        if not models:
            raise CodexError("当前账号未列出支持图片的模型。请检查账号权限和 Codex 版本。")
        return models, default or models[0]

    def model_options(self):
        models, default = self.catalog()
        config = self.call("config/read", {"includeLayers": False})["config"]
        preferred = config.get("model")
        if preferred in models:
            return models, preferred, f"已匹配本机配置的 {preferred}。"
        reason = "本机配置的模型不在可用看图列表中" if preferred else "本机未指定模型"
        return models, default, f"{reason}，推荐使用 {default}。"

    def answer(self, inputs):
        result = self.call("turn/start", {"threadId": self.thread, "input": inputs})
        turn_id = result["turn"]["id"]
        streamed = set()
        commentary = set()
        for message in self.messages():
            method = message["method"]
            params = message.get("params", {})
            if params.get("threadId") != self.thread:
                continue
            if method == "thread/compacted" or (method == "item/completed"
                                                 and params["item"]["type"] == "contextCompaction"):
                self.compacted = True
                continue
            if method == "turn/completed" and params["turn"]["id"] == turn_id:
                turn = params["turn"]
                if turn["status"] != "completed":
                    info = (turn.get("error") or {}).get("codexErrorInfo")
                    if info == "usageLimitExceeded":
                        raise CodexError("当前账号的 Codex 额度已用完，请在 Codex 查看恢复时间。")
                    if info == "contextWindowExceeded":
                        raise CodexLimitError("本题已超出 Codex 的上下文限制，完整历史仍保留在本机。")
                    raise CodexError("Codex 未完成回答，请在 Codex 检查登录、额度和网络连接。")
                return
            if params.get("turnId") != turn_id:
                continue
            if method in ("item/started", "item/completed"):
                item = params["item"]
                if item["type"] != "agentMessage":
                    continue
                if item.get("phase") == "commentary":
                    commentary.add(item["id"])
                elif method == "item/completed" and item["id"] not in streamed:
                    yield item["text"]
            elif method == "item/agentMessage/delta" and params["itemId"] not in commentary:
                streamed.add(params["itemId"])
                yield params["delta"]

    def start_thread(self, model, previous, compact):
        models, _ = self.catalog()
        if model not in models:
            raise CodexError("当前账号不可用此模型，请在设置中重新选择 Codex 看图模型。")
        self.source = f"codex:{model}:{self.account}"
        history = self.archive.history(UUID(previous)) if previous else []
        if previous and (not history or history[-1].source != self.source):
            raise CodexError(NO_CONTEXT)
        result = self.call("thread/start", {
            "model": model, "modelProvider": "openai", "ephemeral": True,
            "sandbox": "read-only", "approvalPolicy": "never",
            "developerInstructions": SOLUTION_PROMPT + "\n仅根据所给材料解题。不要使用工具、读取文件、联网或执行代码，直接输出答案。",
        })
        if result["model"] != model:
            raise CodexError("Codex 返回的模型与所选模型不一致，请重新检测。")
        self.thread = result["thread"]["id"]
        # Restore only completed turns, in their original roles. This does not run a model turn.
        self.compacted = compact
        for turn in compact_replies(history) if compact else history:
            content = [{"type": "input_text", "text": turn.user_text}]
            for shot in turn.images:
                url = f"data:{shot.media_type};base64," + b64encode(shot.content).decode("ascii")
                content.append({"type": "input_image", "image_url": url})
            self.call("thread/inject_items", {"threadId": self.thread, "items": [
                {"type": "message", "role": "user", "content": content},
                {"type": "message", "role": "assistant", "phase": "final_answer",
                 "content": [{"type": "output_text", "text": turn.answer}]},
            ]})
        self.last = history[-1] if history else None
        self.rounds = len(history)
        self.image_count = sum(t.image_count for t in history)

    def solve(self, fields, images):
        previous = fields.get("previous_id")
        model = fields["codex_model"]
        if not previous and not images:
            raise CodexError("请先添加题图。")
        if self.process and self.process.poll() is not None:
            self.close()
        compact = fields.get("compact") == "true"
        if self.thread and (not previous or compact or self.compacted):
            self.close()
        restored = bool(previous and not self.thread)
        if not self.thread:
            self.start_thread(model, previous, compact)
        else:
            self.connect()
            if not self.last or str(self.last.id) != previous or self.source != f"codex:{model}:{self.account}":
                raise CodexError(NO_CONTEXT)
        prompt = None
        if previous:
            prompt = fields.get("followup") or (SUPPLEMENT_PROMPT if images else REVIEW_PROMPT)
        uid = uuid4()
        context = self.last.context_id if previous else uid
        text = solution_text(fields["answer_language"], fields.get("instructions"), prompt, screenshot_count=len(images))
        inputs = [{"type": "text", "text": text}]
        inputs.extend({"type": "image", "url": "data:image/png;base64," + image} for image in images)
        emit("started", id=str(uid), context_id=str(context), input_mode="image", model=model, restored=restored)
        chunks = []
        for chunk in self.answer(inputs):
            chunks.append(chunk)
            emit("delta", text=chunk)
        answer = "".join(chunks)
        if not answer.strip():
            raise CodexError("Codex 没有返回答案。")
        result = SolutionResult(
            id=uid, context_id=context, previous_id=previous, input_mode="image", problem_statement=None,
            answer=answer, created_at=datetime.now(timezone.utc), screenshot_count=len(images),
        )
        self.archive.save(result, [Screenshot(b64decode(image), "image/png") for image in images], prompt,
                          user_text=text, source=self.source)
        self.last = result
        self.rounds += 1
        self.image_count += len(images)
        emit("done", id=str(uid), context_id=str(context), model=model,
             rounds=self.rounds, images=self.image_count, compacted=self.compacted)


def main():
    archive = Archive(Settings().data_dir / "codemate.sqlite3")
    archive.initialize()
    client = Codex(archive)
    try:
        for line in sys.stdin.buffer:
            command = json.loads(line)
            try:
                if command["op"] == "models":
                    models, default, message = client.model_options()
                    emit("models", models=models, default=default, message=message)
                elif command["op"] == "solve":
                    client.solve(command["fields"], command["images"])
            except (CodexError, OSError, sqlite3.Error) as exc:
                client.close()
                if isinstance(exc, sqlite3.Error):
                    emit("error", message="解答已生成，但本地归档失败。")
                elif isinstance(exc, CodexLimitError):
                    emit("error", stage="context_limit", message=str(exc))
                else:
                    emit("error", message=str(exc) if isinstance(exc, CodexError) else INSTALL)
    finally:
        client.close()


if __name__ == "__main__":
    main()
