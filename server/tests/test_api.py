import base64
import json
import os
import sys
from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

import codemate.app as api
from codemate.config import ModelEndpoint, Settings
from codemate.prompts import EXTRACTION_PROMPT, REVIEW_PROMPT, SCREENSHOT_REVIEW, SOLUTION_PROMPT, SUPPLEMENT_PROMPT


@pytest.fixture
def png():
    output = BytesIO()
    Image.new("RGB", (4, 4), color="white").save(output, "PNG")
    return output.getvalue()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        solver=ModelEndpoint(base_url="https://vision.example.test/v1", model="vision-solver"),
        text_solver=ModelEndpoint(base_url="https://text.example.test/v1", model="text-solver"),
        extractor=ModelEndpoint(base_url="https://extract.example.test/v1", model="vision-extractor"),
    )


def _upstream_stream(*fragments, complete=True):
    frames = [
        {"choices": [{"delta": {"content": fragment}, "finish_reason": None}]}
        for fragment in fragments
    ]
    if complete:
        frames.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    body = "".join(f"data: {json.dumps(frame, ensure_ascii=False)}\n\n" for frame in frames)
    if complete:
        body += "data: [DONE]\n\n"
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body)


def _events(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return [
        (kind.removeprefix("event: "), json.loads(data.removeprefix("data: ")))
        for frame in response.text.strip().split("\n\n")
        for kind, data in [frame.splitlines()]
    ]


def _post_shot(client, png, **data):
    return client.post(
        "/api/solutions",
        data=data,
        files={"screenshots": ("question.png", png, "image/png")},
    )


def test_image_mode_sends_all_images_in_one_request_and_archives_them(settings, png):
    requests = []

    def model(request):
        requests.append((request.url, json.loads(request.content)))
        return _upstream_stream("题意", "\n解答")

    transport = httpx.MockTransport(model)
    with TestClient(api.create_app(settings, transport=transport)) as client:
        response = client.post(
            "/api/solutions",
            data={"input_mode": "image", "instructions": "用 Python 解答"},
            files=[
                ("screenshots", (f"shot-{index}.png", png, "image/png"))
                for index in range(1, 10)
            ],
        )
        events = _events(response)
        assert [kind for kind, _ in events] == ["started", "delta", "delta", "done"]
        solution_id = events[0][1]["id"]
        assert events[-1][1]["id"] == solution_id
        assert len(requests) == 1
        url, payload = requests[0]
        assert str(url) == "https://vision.example.test/v1/chat/completions"
        assert payload["stream"] is True
        assert payload["messages"][0] == {"role": "system", "content": SOLUTION_PROMPT}
        parts = payload["messages"][-1]["content"]
        assert "用 Python 解答" in parts[0]["text"]
        assert [part["type"] for part in parts] == ["text"] + ["image_url"] * 9
        encoded = parts[1]["image_url"]["url"].removeprefix("data:image/png;base64,")
        assert base64.b64decode(encoded) == png

        result = client.get(f"/api/solutions/{solution_id}").json()
        assert result["answer"] == "题意\n解答"
        assert result["screenshot_count"] == 9
        assert result["context_id"] == solution_id
        stored = client.get(f"/api/solutions/{solution_id}/screenshots/9")
        assert stored.content == png
        assert stored.headers["content-type"] == "image/png"
        assert client.get("/api/solutions").json()[0]["id"] == solution_id


def test_text_mode_sends_images_to_extractor_and_only_text_to_solver(settings, png):
    calls = []

    def model(request):
        body = json.loads(request.content)
        calls.append((request.url.host, body))
        if body["model"] == "vision-extractor":
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "求数组的最大元素"}, "finish_reason": "stop"}]
            })
        return _upstream_stream("线性扫描一遍")

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        events = _events(_post_shot(client, png, input_mode="text"))
        assert [kind for kind, _ in events] == ["started", "question", "delta", "done"]
        assert events[1][1]["problem_statement"] == "求数组的最大元素"
        assert [host for host, _ in calls] == ["extract.example.test", "text.example.test"]
        assert calls[0][1]["messages"][-1]["content"][1]["type"] == "image_url"
        assert calls[0][1]["stream"] is False
        solve = calls[1][1]
        assert solve["model"] == "text-solver"
        assert solve["stream"] is True
        assert isinstance(solve["messages"][-1]["content"], str)
        assert "求数组的最大元素" in solve["messages"][-1]["content"]
        saved = client.get(f"/api/solutions/{events[-1][1]['id']}").json()
        assert saved["problem_statement"] == "求数组的最大元素"


def test_text_choice_supplement_keeps_options_and_separates_prompts(settings, png):
    partial = "第 15 题（单选）\n下列哪个表达式不等于 2？\nA. 1 + 1\n〔缺失〕"
    complete = partial.replace("〔缺失〕", "B. 3 - 1\nC. 4 / 2\nD. 2 % 2")
    statements = iter([partial, complete])
    calls = []

    def model(request):
        body = json.loads(request.content)
        calls.append(body["messages"])
        if body["model"] == "vision-extractor":
            return httpx.Response(200, json={"choices": [{"message": {"content": next(statements)}}]})
        return _upstream_stream("请补拍剩余选项" if len(calls) == 2 else "**第 15 题　D**")

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        first = _events(_post_shot(client, png, input_mode="text"))[-1][1]
        second = _events(_post_shot(client, png, input_mode="text", previous_id=first["id"]))
        assert second[-1][1]["context_id"] == first["context_id"]
        assert [messages[0]["content"] for messages in calls] == [
            EXTRACTION_PROMPT, SOLUTION_PROMPT, EXTRACTION_PROMPT, SOLUTION_PROMPT,
        ]
        assert partial in calls[2][-1]["content"][0]["text"]
        assert complete in calls[3][-1]["content"]
        assert SUPPLEMENT_PROMPT in calls[3][-1]["content"]
        assert all(isinstance(message["content"], str) for message in calls[3])


def test_followup_uses_previous_answer_and_keeps_context(settings, png):
    calls = []

    def model(request):
        calls.append(json.loads(request.content))
        return _upstream_stream("第一版解法" if len(calls) == 1 else "补图后的解法")

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        first_id = _events(_post_shot(client, png))[-1][1]["id"]
        followup = _events(_post_shot(client, png, previous_id=first_id))[-1][1]
        assert followup["id"] != first_id
        assert followup["context_id"] == first_id
        messages = calls[1]["messages"]
        assert messages[-2] == {"role": "assistant", "content": "第一版解法"}
        assert SCREENSHOT_REVIEW not in messages[1]["content"][0]["text"]
        assert SCREENSHOT_REVIEW in messages[-1]["content"][0]["text"]
        assert SUPPLEMENT_PROMPT in messages[-1]["content"][0]["text"]
        assert [m["content"][1]["type"] for m in messages if m["role"] == "user"] == ["image_url"] * 2
        result = client.get(f"/api/solutions/{followup['id']}").json()
        assert result["previous_id"] == first_id
        assert result["answer"] == "补图后的解法"


def test_text_followup_keeps_editor_lines_separate_from_old_code(settings, png):
    original = "返回第一个负数的位置。\n预置模板：def first_negative(values): pass"
    latest = "图 1 失败用例：[0, 5, -2]\n图 2 用户作答\n第 37 行  if value <= 0:"
    extracted = iter([original, latest])
    calls = []

    def model(request):
        body = json.loads(request.content)
        calls.append(body["messages"])
        if body["model"] == "vision-extractor":
            return httpx.Response(200, json={"choices": [{"message": {"content": next(extracted)}}]})
        return _upstream_stream("上轮解法" if len(calls) == 2 else "核对结果")

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        first = _events(_post_shot(client, png, input_mode="text"))[-1][1]
        events = _events(client.post("/api/solutions", data={
            "input_mode": "text", "previous_id": first["id"], "followup": "这个版本呢？",
        }, files=[("screenshots", (f"shot{i}.png", png, "image/png")) for i in (1, 2)]))
        assert len(calls) == 4
        assert calls[2][0]["content"] == EXTRACTION_PROMPT
        assert original in calls[2][-1]["content"][0]["text"]
        assert events[1][1]["problem_statement"] == latest
        messages = calls[3]
        assert all(isinstance(m["content"], str) for m in messages)
        assert messages[-2] == {"role": "assistant", "content": "上轮解法"}
        text = messages[-1]["content"]
        assert "本轮补充 2 张截图" in text and SCREENSHOT_REVIEW in text
        assert "这个版本呢？" in text and latest in text and original not in text
        assert SUPPLEMENT_PROMPT not in text


def test_no_image_followups_replay_only_the_selected_branch(settings, png):
    calls = []

    def model(request):
        calls.append(json.loads(request.content)["messages"])
        return _upstream_stream(f"解答{len(calls)}")

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        first = _events(_post_shot(client, png))[-1][1]["id"]

        def ask(previous, feedback=""):
            response = client.post("/api/solutions", data={"previous_id": previous, "followup": feedback})
            return _events(response)[-1][1]

        second = ask(first, "请核对边界条件")
        assert second["context_id"] == first
        assert "请核对边界条件" in calls[1][-1]["content"]
        assert client.get(f"/api/solutions/{second['id']}").json()["screenshot_count"] == 0
        ask(first, "另一条分支")
        third = ask(second["id"])
        assert third["context_id"] == first
        messages = calls[-1]
        assert [m["role"] for m in messages] == ["system", "user", "assistant", "user", "assistant", "user"]
        assert messages[1]["content"][1] == calls[0][1]["content"][1]
        assert messages[2]["content"] == "解答1"
        assert messages[3] == calls[1][-1]
        assert "请核对边界条件" in messages[3]["content"]
        assert messages[4]["content"] == "解答2"
        assert REVIEW_PROMPT in messages[-1]["content"]
        assert SCREENSHOT_REVIEW not in messages[-1]["content"]
        fresh = _events(_post_shot(client, png))[-1][1]
        assert fresh["id"] == fresh["context_id"] != first
        assert len(calls[-1]) == 2


def test_text_followup_reuses_question_without_another_extraction(settings, png):
    calls = []

    def model(request):
        data = json.loads(request.content)
        calls.append(data)
        if not data["stream"]:
            return httpx.Response(200, json={"choices": [{"message": {"content": "原始题干"}}]})
        return _upstream_stream("初次回答")

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        first = _events(_post_shot(client, png, input_mode="text"))[-1][1]["id"]
        result = client.post("/api/solutions", data={"previous_id": first, "input_mode": "text"})
        assert [event for event, _ in _events(result)] == ["started", "delta", "done"]
        assert len(calls) == 3
        messages = calls[-1]["messages"]
        assert all(isinstance(m["content"], str) for m in messages)
        assert "原始题干" in messages[1]["content"]
        assert messages[2]["content"] == "初次回答"


@pytest.mark.parametrize("mode", ["image", "text"])
def test_complete_history_after_restart_and_route_guard(settings, png, mode):
    sent = []

    def model(request):
        body = json.loads(request.content)
        if not body["stream"]:
            return httpx.Response(200, json={"choices": [{"message": {"content": "原题和样例"}}]})
        sent.append(body["messages"])
        return _upstream_stream(f"解答{len(sent)}")

    def open_app():
        return TestClient(api.create_app(settings, transport=httpx.MockTransport(model)))

    with open_app() as client:
        first = _events(_post_shot(client, png, input_mode=mode, instructions="Python3\n首轮资料 P1"))[-1][1]
        second = _events(_post_shot(client, png, input_mode=mode, previous_id=first["id"],
                                    followup="补图 F2", instructions="Java"))[-1][1]
    with open_app() as client:
        data = {"previous_id": second["id"], "input_mode": mode, "followup": "复述原文"}
        third = _events(client.post("/api/solutions", data=data))[-1][1]
        assert (third["rounds"], third["images"], third["context_id"]) == (3, 2, first["id"])
        assert sent[2][1] == sent[0][1] and sent[2][3] == sent[1][3]
        assert "首轮资料 P1" in str(sent[2][1]) and "Java" in str(sent[2][3]) and "补图 F2" in str(sent[2][3])
        assert "首轮资料 P1" not in str(sent[2][-1])
        assert ("image_url" in str(sent[2])) == (mode == "image")
        assert sent[2][2::2] == [{"role":"assistant","content":"解答1"},{"role":"assistant","content":"解答2"}]
    (settings.solver if mode == "image" else settings.text_solver).model = "different-model"
    with open_app() as changed:
        assert changed.post("/api/solutions", data=data).status_code == 409
        assert len(sent) == 3


def test_context_limit_requires_explicit_retry_and_preserves_source(settings, png):
    requests = []
    program = "```python\nprint(42)\n```"

    def model(request):
        requests.append(json.loads(request.content)["messages"])
        if len(requests) == 4:
            return httpx.Response(400, json={"error":{"code":"context_length_exceeded"}})
        return _upstream_stream({1:"旧版本", 2:program, 3:"边界分析"}.get(len(requests), "完成"))

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        first = _events(_post_shot(client, png))[-1][1]
        def ask(parent, **opts):
            return _events(client.post("/api/solutions",data={"previous_id":parent["id"],**opts}))[-1][1]
        second = ask(first,followup="修正")
        third = ask(second,followup="请检查")
        assert ask(third)["stage"] == "context_limit"
        assert len(requests) == 4 and "旧版本" in str(requests[-1])
        fourth = ask(third,compact="true")
        assert fourth["compacted"] and "旧版本" not in str(requests[-1])
        assert requests[-1][1] == requests[0][1] and requests[-1][4]["content"] == program
        assert requests[-1][6]["content"] == "边界分析" and "修正" in str(requests[-1][3])
        ask(fourth)
        assert "旧版本" in str(requests[-1])


def test_new_question_still_needs_images_and_followup_needs_parent(settings, png):
    with TestClient(api.create_app(settings)) as client:
        assert client.post("/api/solutions", data={"input_mode": "image"}).status_code == 422
        assert _post_shot(client, png, followup="补充").status_code == 422
        assert client.post("/api/solutions", data={"previous_id": str(uuid4())}).status_code == 404


def test_interrupted_stream_is_not_archived_as_completed(settings, png):
    transport = httpx.MockTransport(lambda _: _upstream_stream("半段解答", complete=False))
    with TestClient(api.create_app(settings, transport=transport)) as client:
        events = _events(_post_shot(client, png))
        assert [kind for kind, _ in events] == ["started", "delta", "error"]
        assert events[-1][1]["stage"] == "solution"
        assert client.get(f"/api/solutions/{events[0][1]['id']}").status_code == 404


def test_extraction_failure_does_not_call_solver(settings, png):
    calls = []

    def model(request):
        calls.append(request.url.host)
        return httpx.Response(502, json={"error": {"message": "private upstream response"}})

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        events = _events(_post_shot(client, png, input_mode="text"))
        assert [kind for kind, _ in events] == ["started", "error"]
        assert events[-1][1]["stage"] == "extraction"
        assert "502" in events[-1][1]["message"]
        assert "private" not in events[-1][1]["message"]
        assert calls == ["extract.example.test"]


def test_invalid_and_excess_screenshots_are_rejected(settings, png):
    def unexpected_model_call(_):
        pytest.fail("Invalid input reached the model")

    transport = httpx.MockTransport(unexpected_model_call)
    with TestClient(api.create_app(settings, transport=transport)) as client:
        assert _post_shot(client, b"not an image").status_code == 415
        too_many = client.post(
            "/api/solutions",
            files=[("screenshots", ("shot.png", png, "image/png"))] * 10,
        )
        assert too_many.status_code == 422


def test_request_size_limit_is_enforced_before_model_access(settings, png, monkeypatch):
    monkeypatch.setattr(api, "MAX_REQUEST_BYTES", 100)
    with TestClient(api.create_app(settings)) as client:
        assert _post_shot(client, png).status_code == 413


def test_missing_provider_is_visible(settings, png):
    settings.solver = ModelEndpoint()
    settings.extractor = ModelEndpoint()
    with TestClient(api.create_app(settings)) as client:
        status = client.get("/health").json()
        assert status == {
            "status": "ok",
            "image_solver_configured": False,
            "text_solver_configured": True,
            "extractor_configured": False,
        }
        assert _post_shot(client, png).status_code == 503
        assert _post_shot(client, png, input_mode="text").status_code == 503


@pytest.mark.skipif(sys.platform not in ("darwin", "win32"), reason="Desktop profile storage")
def test_desktop_profiles_use_local_credentials_and_separate_routes(settings, png, tmp_path, monkeypatch):
    solver, extractor = str(uuid4()), str(uuid4())
    profiles = {
        solver: dict(base_url="https://custom.example.test/v1", model="custom", vision=False,
                     api_key="test-only", headers={"X-Group": "demo"}, extra_body={"temperature": 0.4}),
        extractor: dict(base_url="https://ocr.example.test/v1", model="scan", vision=True),
    }
    if sys.platform == "darwin":
        from cryptography.fernet import Fernet
        from keyring.backends.macOS import Keyring

        monkeypatch.setenv("HOME", str(tmp_path))
        key = Fernet.generate_key().decode()
        keys = {("CodeMate", "local-encryption-v1"): key}
        monkeypatch.setattr(Keyring, "get_password", lambda self, name, account: keys[(name, account)])
        payload = {"models_keychain": Fernet(key).encrypt(json.dumps(profiles).encode()).decode()}
        file = tmp_path / "Library/Application Support/CodeMate/settings.json"
    else:
        import win32crypt

        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        protected = win32crypt.CryptProtectData(json.dumps(profiles).encode(), "CodeMate", None, None, None, 1)
        payload = {"models_dpapi": base64.b64encode(protected).decode("ascii")}
        file = tmp_path / "CodeMate" / "settings.json"
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps(payload))
    calls = []

    def model(request):
        calls.append(request.url.host)
        body = json.loads(request.content)
        if body["model"] == "scan":
            assert not body["stream"] and "authorization" not in request.headers
            return httpx.Response(200, json={"choices": [{"message": {"content": "题干"}}]})
        assert request.headers["authorization"] == "Bearer test-only"
        assert request.headers["x-group"] == "demo" and body["temperature"] == 0.4
        assert body["stream"] and "题干" in body["messages"][1]["content"]
        return _upstream_stream("解答")

    with TestClient(api.create_app(settings, transport=httpx.MockTransport(model))) as client:
        assert client.get("/health").headers["X-CodeMate-Profiles"] == "1"
        assert _post_shot(client, png, solver_id=solver).status_code == 422
        assert _post_shot(client, png, solver_id=str(uuid4())).status_code == 422
        assert not calls
        result = _post_shot(client, png, input_mode="text", solver_id=solver, extractor_id=extractor)
        assert _events(result)[-1][0] == "done"
        assert calls == ["ocr.example.test", "custom.example.test"]
        assert "test-only" not in client.get("/api/solutions").text
