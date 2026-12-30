import base64
import sys

import pytest

from codemate import codex
from codemate.archive import Archive
from codemate.prompts import SCREENSHOT_REVIEW


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Finder launch")
def test_finder_discovers_bundled_codex(monkeypatch):
    bundled = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
    monkeypatch.setattr(codex.shutil, "which", lambda path: path if path == bundled else None)
    assert codex.executable() == bundled


def test_catalog_uses_own_login_and_only_image_models(tmp_path, monkeypatch):
    client = codex.Codex(Archive(tmp_path / "log.db"))
    client.process = object()
    account = {"type": "apiKey"}
    pages = iter([
        {"data": [{"model": "text", "inputModalities": ["text"], "isDefault": True}], "nextCursor": "2"},
        {"data": [{"model": "other-vision", "inputModalities": ["text", "image"], "isDefault": False}]},
    ])

    def request(method, params):
        if method == "account/read":
            return {"account": account}
        assert method == "model/list" and not params["includeHidden"]
        return next(pages)

    monkeypatch.setattr(client, "call", request)
    with pytest.raises(codex.CodexError, match="ChatGPT"):
        client.catalog()
    account["type"] = "chatgpt"
    assert client.catalog() == (["other-vision"], "other-vision")


@pytest.mark.parametrize("preferred, expected", [
    ("local-vision", "local-vision"), ("text-only", "default-vision"), (None, "default-vision"),
])
def test_recommend_own_config_only_if_available(tmp_path, monkeypatch, preferred, expected):
    client = codex.Codex(Archive(tmp_path / "log.db"))
    allowed = ["default-vision", "local-vision"]
    monkeypatch.setattr(client, "catalog", lambda: (allowed, allowed[0]))

    def request(method, params):
        assert method == "config/read" and not params["includeLayers"]
        return {"config": {"model": preferred, "other_field": "private-value"}}

    monkeypatch.setattr(client, "call", request)
    models, selected, message = client.model_options()
    assert models == allowed and selected == expected
    assert expected in message and "private-value" not in message


def test_new_thread_followup_and_stream(tmp_path, monkeypatch):
    archive = Archive(tmp_path / "log.db")
    archive.initialize()
    client = codex.Codex(archive)
    monkeypatch.setattr(client, "connect", lambda: None)
    monkeypatch.setattr(client, "catalog", lambda: (["vision"], "vision"))
    threads, turns, events = [], [], []
    monkeypatch.setattr(codex, "emit", lambda event, **data: events.append((event, data)))

    def request(method, params):
        if method == "thread/start":
            assert params["ephemeral"] and params["sandbox"] == "read-only"
            assert params["modelProvider"] == "openai"
            threads.append(str(len(threads)))
            return {"thread": {"id": threads[-1]}, "model": "vision"}
        assert method == "turn/start"
        turns.append(params)
        return {"turn": {"id": "active"}}

    def messages():
        ids = {"turnId": "active", "threadId": threads[-1]}
        item = {"type": "agentMessage", "id": "a", "phase": "commentary"}
        yield {"method": "item/started", "params": {**ids, "item": item}}
        for key, chunk in [("a", "skip"), ("b", "解"), ("b", "答")]:
            yield {"method": "item/agentMessage/delta", "params": {**ids, "itemId": key, "delta": chunk}}
        yield {"method": "item/completed", "params": {**ids, "item": {"type": "agentMessage", "id": "b", "text": "解答"}}}
        yield {"method": "turn/completed", "params": {**ids, "turn": {"id": "active", "status": "completed"}}}

    monkeypatch.setattr(client, "call", request)
    monkeypatch.setattr(client, "messages", messages)
    fields = {"codex_model": "vision", "answer_language": "简体中文", "instructions": "Python3"}
    image = base64.b64encode(b"example").decode()
    with pytest.raises(codex.CodexError, match="不可用"):
        client.solve({**fields, "codex_model": "missing"}, [image])
    client.solve(fields, [image] * 9)
    assert [e for e, d in events] == ["started", "delta", "delta", "done"]
    first = client.last
    client.solve({**fields, "previous_id": str(first.id), "followup": "请解释"}, [])
    assert first.context_id == client.last.context_id
    client.solve({**fields, "previous_id": str(client.last.id)}, [image])
    history = archive.history(client.last.id)
    assert [len(t.images) for t in history] == [9, 0, 1]
    assert [t.prompt for t in history] == [None, "请解释", codex.SUPPLEMENT_PROMPT]
    assert all(t.answer == "解答" for t in history)
    client.solve(fields, [image])
    assert first.context_id != client.last.context_id and not client.last.previous_id
    assert [turn["threadId"] for turn in turns] == ["0", "0", "0", "1"]
    assert [len(turn["input"]) for turn in turns] == [10, 1, 2, 2]
    assert [SCREENSHOT_REVIEW in turn["input"][0]["text"] for turn in turns] == [False, False, True, False]
    assert "请解释" not in turns[-1]["input"][0]["text"]
    with pytest.raises(codex.CodexError, match="会话已结束"):
        client.solve({**fields, "previous_id": str(first.id)}, [])


def test_restart_injects_original_turns_and_checks_account(tmp_path, monkeypatch):
    archive = Archive(tmp_path / "session.db")
    archive.initialize()
    injected = []
    calls = []
    monkeypatch.setattr(codex, "emit", lambda event, **data: calls.append((event, data)))
    monkeypatch.setattr(codex.Codex, "connect", lambda self: None)
    monkeypatch.setattr(codex.Codex, "catalog", lambda self: (["vision"], "vision"))
    monkeypatch.setattr(codex.Codex, "answer", lambda self, inputs: iter(["已核对 " + inputs[0]["text"]]))
    def rpc(self, method, params):
        if method == "thread/start":
            return {"model":"vision","thread":{"id":"temporary"}}
        assert method == "thread/inject_items"
        injected.append(params["items"])
        return {}
    monkeypatch.setattr(codex.Codex,"call",rpc)
    c = codex.Codex(archive)
    fields = {"answer_language":"简体中文","codex_model":"vision"}
    c.solve({**fields, "instructions":"第一轮 F1"}, ["YQ=="])
    c.solve({**fields, "previous_id":str(c.last.id), "followup":"第二轮 F2"}, ["Yg=="])
    assert SCREENSHOT_REVIEW in c.last.answer and "第二轮 F2" in c.last.answer
    assert not injected
    follow = {**fields,"previous_id":str(c.last.id)}
    other = codex.Codex(archive)
    other.account = "another-account"
    with pytest.raises(codex.CodexError, match="账号"):
        other.solve(follow, [])
    assert not injected
    restored = codex.Codex(archive)
    restored.solve(follow, [])
    assert calls[-3][1]["restored"]
    assert calls[-1][1]["rounds"] == 3 and calls[-1][1]["images"] == 2
    assert [m["role"] for pair in injected for m in pair] == ["user","assistant"]*2
    for pair, original, raw in zip(injected,archive.history(c.last.id),["YQ==","Yg=="],strict=True):
        assert pair[0]["content"][0]["text"] == original.user_text
        assert pair[0]["content"][1]["image_url"] == "data:image/png;base64," + raw
        assert pair[1]["content"][0]["text"] == original.answer
