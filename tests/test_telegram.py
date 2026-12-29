"""The bot against a fake Telegram: who is served, what is queued, what is sent."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests

from video_agent.telegram_bot import Bot, TelegramAPI, TelegramError, TelegramOutbox, parse_allowed, split_message

from .conftest import CHAT

TOKEN = "123:SECRET"


class FakeSession:
    """Answers Bot API calls and remembers them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], list[str]]] = []
        self.answers: dict[str, list[Any]] = {}
        self.proxies: dict[str, str] = {}
        self._next_id = 100

    def post(self, url: str, data: dict[str, Any], files: Any, timeout: float) -> Any:
        method = url.rsplit("/", 1)[1]
        self.calls.append((method, dict(data), sorted(files or {})))
        queued = self.answers.get(method)
        if queued:
            item = queued.pop(0)
            if isinstance(item, Exception):
                raise item
            body = item
        else:
            self._next_id += 1
            result: Any = {"message_id": self._next_id, "username": "test_bot", "file_path": "voice/f.oga"}
            body = {"ok": True, "result": [] if method == "getUpdates" else result}
        return SimpleNamespace(json=lambda: body, status_code=body.get("error_code", 200))

    def get(self, url: str, timeout: float) -> Any:
        return SimpleNamespace(content=b"OggS", raise_for_status=lambda: None)

    def sent(self, method: str) -> list[dict[str, Any]]:
        return [data for name, data, _ in self.calls if name == method]


class FakeStudio:
    def __init__(self) -> None:
        self.cancel = threading.Event()
        self.events: list[tuple] = []
        self.block: threading.Event | None = None

    def on_voice(self, chat_id: int, audio: Path) -> None:
        self.events.append(("voice", audio.suffix, audio.read_bytes()))

    def on_text(self, chat_id: int, text: str) -> None:
        self.events.append(("text", text))
        if self.block:
            self.block.wait(5)
        if text == "crash":
            raise RuntimeError("boom")

    def on_decision(self, chat_id: int, approval_id: str, action: str) -> None:
        self.events.append(("decision", approval_id, action))

    def on_command(self, chat_id: int, command: str) -> None:
        self.events.append(("command", command))

    def recover(self) -> None:
        self.events.append(("recover",))


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def bot(session: FakeSession, tmp_path: Path, tracer) -> Bot:
    api = TelegramAPI(TOKEN, session=session, sleep=lambda s: None)
    return Bot(FakeStudio(), api, {CHAT}, tmp_path / "inbox", tracer)


def message(n: int, chat: int = CHAT, **content: Any) -> dict[str, Any]:
    return {"update_id": n, "message": {"message_id": n, "chat": {"id": chat}, **content}}


def click(n: int, data: str) -> dict[str, Any]:
    return {"update_id": n, "callback_query": {
        "id": "cb", "data": data, "message": {"message_id": 5, "chat": {"id": CHAT}},
    }}


def serve(bot: Bot, session: FakeSession, *updates: dict[str, Any]) -> list[tuple]:
    session.answers["getUpdates"] = [{"ok": True, "result": list(updates)}]
    assert bot.serve(max_polls=2, sleep=lambda s: None) == 0
    return bot.studio.events


def test_voice_text_commands_and_clicks_reach_the_studio(bot, session) -> None:
    events = serve(
        bot, session, message(1, voice={"file_id": "f", "duration": 5}), message(2, text="daha kısa olsun"),
        message(3, text="/new"), click(4, "yes:abc123"),
    )
    assert events == [
        ("recover",), ("voice", ".oga", b"OggS"), ("text", "daha kısa olsun"), ("command", "/yeni"),
        ("decision", "abc123", "yes"),
    ]
    assert not list(bot.inbox.glob("*"))  # recordings are not kept
    assert session.sent("answerCallbackQuery") and session.sent("editMessageReplyMarkup")
    assert session.sent("getUpdates")[1]["offset"] == 5


def test_strangers_are_not_served(bot, session) -> None:
    events = serve(bot, session, message(1, chat=666, text="hi"), message(2, chat=666, voice={"file_id": "f"}))
    assert events == [("recover",)]
    assert all(m["chat_id"] == 666 and "şəxsidir" in m["text"] for m in session.sent("sendMessage"))


def test_one_failed_task_does_not_stop_the_bot(bot, session) -> None:
    assert ("text", "next") in serve(bot, session, message(1, text="crash"), message(2, text="next"))


def test_stop_works_while_busy_and_clears_the_queue(bot, session) -> None:
    bot.studio.block = threading.Event()
    worker = threading.Thread(target=bot._work, daemon=True)
    worker.start()
    bot.handle(message(1, text="long job"))
    for _ in range(200):
        if bot.busy.is_set():
            break
        time.sleep(0.01)
    bot.handle(message(2, text="queued"))
    bot.handle(message(3, text="/stop"))
    assert bot.studio.cancel.is_set()
    bot.studio.block.set()
    bot.tasks.put(None)
    worker.join(5)
    assert bot.studio.events == [("text", "long job")]
    assert any("növbəyə" in m["text"] for m in session.sent("sendMessage"))


def test_bot_waits_for_a_connection_at_start(bot, session) -> None:
    import requests

    session.answers["getMe"] = [requests.ConnectionError() for _ in range(7)]
    waits: list[float] = []
    session.answers["getUpdates"] = [{"ok": True, "result": [message(1, text="hi")]}]
    assert bot.serve(max_polls=1, sleep=waits.append) == 0
    assert waits and ("text", "hi") in bot.studio.events


def test_wrong_token_and_second_instance_stop_the_program(bot, session) -> None:
    session.answers["getMe"] = [{"ok": False, "error_code": 401, "description": "Unauthorized"}]
    assert bot.serve(max_polls=1) == 3
    session.answers["getUpdates"] = [{"ok": False, "error_code": 409, "description": "Conflict"}]
    assert bot.serve(max_polls=1) == 3


def test_errors_never_contain_the_token(session, tracer) -> None:
    api = TelegramAPI(TOKEN, session=session, sleep=lambda s: None)
    for error in (
        requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/x"),
        requests.ReadTimeout(f"https://api.telegram.org/bot{TOKEN}/x"),
    ):
        session.answers["sendMessage"] = [error] * 3
        with pytest.raises(TelegramError) as caught:
            api.send_message(1, "x")
        assert "SECRET" not in str(caught.value)


def test_unclear_send_is_not_repeated(session) -> None:
    """After a read timeout the message may have arrived, so it is not sent again."""
    session.answers["sendMessage"] = [requests.ReadTimeout()]
    with pytest.raises(TelegramError):
        TelegramAPI(TOKEN, session=session, sleep=lambda s: None).send_message(1, "x")
    assert len(session.calls) == 1


def test_rate_limit_is_respected(session) -> None:
    waits: list[float] = []
    session.answers["sendMessage"] = [{"ok": False, "error_code": 429, "parameters": {"retry_after": 7}}]
    TelegramAPI(TOKEN, session=session, sleep=waits.append).send_message(1, "x")
    assert waits == [7]


def test_progress_is_one_edited_message_that_disappears(session, tracer) -> None:
    out = TelegramOutbox(TelegramAPI(TOKEN, session=session), tracer)
    for step in ("a", "a", "b"):
        out.progress(1, step)
    out.text(1, "done")
    assert [c[0] for c in session.calls] == ["sendMessage", "editMessageText", "deleteMessage", "sendMessage"]


def test_video_album_and_buttons(session, tracer, tmp_path: Path) -> None:
    out = TelegramOutbox(TelegramAPI(TOKEN, session=session), tracer)
    file = tmp_path / "a.mp4"
    file.write_bytes(b"x")
    out.video(1, file, "k" * 1500, (1080, 1920), 31.4)
    video = session.sent("sendVideo")[0]
    assert (video["width"], video["height"], video["duration"]) == (1080, 1920, 31) and "caption" not in video
    assert session.sent("sendMessage")[0]["text"] == "k" * 1500
    out.images(1, [(file, str(n)) for n in range(11)])
    assert [c[0] for c in session.calls[-2:]] == ["sendMediaGroup", "sendPhoto"]
    out.approval(1, "abc", "Qiymət: 1.5 kredit")
    buttons = json.loads(session.sent("sendMessage")[-1]["reply_markup"])["inline_keyboard"][0]
    assert [b["callback_data"] for b in buttons] == ["yes:abc", "no:abc", "edit:abc"]


def test_helpers() -> None:
    assert parse_allowed("12, -34,x") == {12, -34} and parse_allowed(None) == set()
    parts = split_message("a" * 5000 + "\nend")
    assert all(len(p) <= 4096 for p in parts) and "".join(parts) == "a" * 5000 + "\nend"
