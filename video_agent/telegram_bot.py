"""Telegram front-end: voice and text in, pictures and videos out, buttons for approvals.

The main thread only listens, so /dayan works while a video is being made. One worker thread
does the work, one message after the other. Only chats listed in TELEGRAM_ALLOWED_CHAT_IDS
are served. Long polling: no domain, no open port.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

import requests

from .studio import Studio
from .texts import commands, t
from .tools import DeliveryError
from .trace import Tracer

TEXT_LIMIT = 4096
CAPTION_LIMIT = 1024
MAX_VOICE_SECONDS = 600
MAX_DOWNLOAD = 20_000_000  # Telegram's own limit for bots
ALIASES = {
    "/start": "/help", "/new": "/yeni", "/stop": "/dayan", "/status": "/durum", "/credits": "/kredit",
}


class TelegramError(DeliveryError):
    """A Bot API failure. `fatal` means retrying will not help (wrong token, second instance)."""

    def __init__(self, message: str, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal


class TelegramAPI:
    """The few Bot API methods we need. Error texts never contain the URL, because it holds the token."""

    def __init__(
        self, token: str, proxy: str | None = None, session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base = f"https://api.telegram.org/bot{token}/"
        self._files = f"https://api.telegram.org/file/bot{token}/"
        self._session = session or requests.Session()
        if proxy:
            self._session.proxies = {"https": proxy, "http": proxy}
        self._sleep = sleep

    def call(
        self, method: str, params: dict[str, Any] | None = None,
        files: Callable[[], dict[str, Any]] | None = None, timeout: float = 30, attempts: int = 3,
    ) -> Any:
        """`files` is a factory, so a retry sends the file from its beginning."""
        for attempt in range(attempts):
            last = attempt == attempts - 1
            opened = files() if files else None
            try:
                response = self._session.post(self._base + method, data=params or {}, files=opened, timeout=timeout)
                body = response.json()
            except requests.ConnectionError:  # nothing reached Telegram: safe to repeat
                if last:
                    raise TelegramError(f"Telegram {method}: no connection.") from None
                self._sleep(2.0**attempt)
                continue
            except (requests.RequestException, ValueError) as exc:
                raise TelegramError(f"Telegram {method} failed: {type(exc).__name__}.") from None
            finally:
                for value in (opened or {}).values():
                    value[1].close()
            if body.get("ok"):
                return body["result"]
            code = body.get("error_code", response.status_code)
            if (code == 429 or code >= 500) and not last:
                self._sleep(min(60, float((body.get("parameters") or {}).get("retry_after", 2.0**attempt))))
                continue
            raise TelegramError(
                f"Telegram {method} failed: {code} {body.get('description', '')}", fatal=code in (401, 404, 409)
            )
        raise AssertionError("unreachable")  # pragma: no cover

    def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"timeout": timeout, "allowed_updates": json.dumps(["message", "callback_query"])}
        if offset is not None:
            params["offset"] = offset
        return self.call("getUpdates", params, timeout=timeout + 15, attempts=1)

    def send_message(self, chat_id: int, text: str, markup: dict[str, Any] | None = None) -> int:
        message_id = 0
        chunks = split_message(text)
        for i, chunk in enumerate(chunks):
            params: dict[str, Any] = {"chat_id": chat_id, "text": chunk}
            if markup and i == len(chunks) - 1:
                params["reply_markup"] = json.dumps(markup)
            message_id = self.call("sendMessage", params)["message_id"]
        return message_id

    def download(self, file_id: str, target: Path) -> None:
        info = self.call("getFile", {"file_id": file_id})
        if info.get("file_size", 0) > MAX_DOWNLOAD:
            raise TelegramError("The file is larger than 20 MB.")
        try:
            response = self._session.get(self._files + info["file_path"], timeout=60)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise TelegramError(f"Telegram download failed: {type(exc).__name__}.") from None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(response.content)


def split_message(text: str, limit: int = TEXT_LIMIT) -> list[str]:
    """Split on line boundaries so that each part fits Telegram's message limit."""
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = ""
        current += line
    if current.strip():
        chunks.append(current)
    return chunks or ["…"]


def parse_allowed(raw: str | None) -> set[int]:
    return {int(x) for x in (raw or "").replace(" ", "").split(",") if x.lstrip("-").isdigit()}


class TelegramOutbox:
    """Shows the agent's output in the chat. Progress is one message that is edited in place."""

    def __init__(self, api: TelegramAPI, tracer: Tracer) -> None:
        self.api = api
        self.tracer = tracer
        self._progress: dict[int, tuple[int, str]] = {}

    def text(self, chat_id: int, text: str) -> None:
        self._clear_progress(chat_id)
        self.api.send_message(chat_id, text)

    def progress(self, chat_id: int, text: str) -> None:
        shown = self._progress.get(chat_id)
        if shown and shown[1] == text:
            return
        if shown:
            self.api.call("editMessageText", {"chat_id": chat_id, "message_id": shown[0], "text": text + "…"})
            self._progress[chat_id] = (shown[0], text)
        else:
            self._progress[chat_id] = (self.api.send_message(chat_id, text + "…"), text)

    def _clear_progress(self, chat_id: int) -> None:
        shown = self._progress.pop(chat_id, None)
        if shown:
            try:
                self.api.call("deleteMessage", {"chat_id": chat_id, "message_id": shown[0]})
            except TelegramError as exc:
                self.tracer.info(f"progress message not removed: {exc}")

    def images(self, chat_id: int, items: Sequence[tuple[Path, str]]) -> None:
        self._clear_progress(chat_id)
        for start in range(0, len(items), 10):  # an album holds 2 to 10 pictures
            group = items[start: start + 10]
            if len(group) == 1:
                path, label = group[0]
                self.api.call(
                    "sendPhoto", {"chat_id": chat_id, "caption": label},
                    files=lambda p=path: {"photo": (p.name, p.open("rb"), "image/jpeg")}, timeout=120,
                )
                continue
            media = [
                {"type": "photo", "media": f"attach://p{i}", "caption": label} for i, (_, label) in enumerate(group)
            ]
            self.api.call(
                "sendMediaGroup", {"chat_id": chat_id, "media": json.dumps(media)},
                files=lambda g=group: {f"p{i}": (p.name, p.open("rb"), "image/jpeg") for i, (p, _) in enumerate(g)},
                timeout=180,
            )

    def video(self, chat_id: int, path: Path, caption: str, size: tuple[int, int], seconds: float) -> None:
        self._clear_progress(chat_id)
        params = {
            "chat_id": chat_id, "width": size[0], "height": size[1], "duration": round(seconds),
            "supports_streaming": "true",
        }
        if len(caption) <= CAPTION_LIMIT:
            params["caption"] = caption
        self.api.call(
            "sendVideo", params, files=lambda: {"video": (path.name, path.open("rb"), "video/mp4")}, timeout=600
        )
        if len(caption) > CAPTION_LIMIT:
            self.api.send_message(chat_id, caption)

    def approval(self, chat_id: int, approval_id: str, text: str) -> None:
        self._clear_progress(chat_id)
        self.api.send_message(chat_id, text, {"inline_keyboard": [[
            {"text": t("button.yes"), "callback_data": f"yes:{approval_id}"},
            {"text": t("button.no"), "callback_data": f"no:{approval_id}"},
            {"text": t("button.edit"), "callback_data": f"edit:{approval_id}"},
        ]]})


class StudioLike(Protocol):
    """The part of Studio that the bot uses."""

    cancel: threading.Event

    def on_voice(self, chat_id: int, audio: Path) -> None: ...
    def on_text(self, chat_id: int, text: str) -> None: ...
    def on_decision(self, chat_id: int, approval_id: str, action: str) -> None: ...
    def on_command(self, chat_id: int, command: str) -> None: ...
    def recover(self) -> None: ...


class Bot:
    def __init__(self, studio: Studio | StudioLike, api: TelegramAPI, allowed: set[int], inbox: Path, tracer: Tracer) -> None:
        self.studio = studio
        self.api = api
        self.allowed = allowed
        self.inbox = inbox
        self.tracer = tracer
        self.tasks: queue.Queue[tuple[str, Callable[[], None]] | None] = queue.Queue()
        self.busy = threading.Event()

    # -- listening ------------------------------------------------------------------------

    def serve(self, poll_timeout: int = 30, max_polls: int | None = None, sleep: Callable[[float], None] = time.sleep) -> int:
        """Listen until Ctrl+C. Without a connection at start, wait for one. Exit codes: 0 stopped, 3 fatal."""
        failures = 0
        while True:
            try:
                me = self.api.call("getMe")
                self.api.call("setMyCommands", {
                    "commands": json.dumps([{"command": c, "description": d} for c, d in commands()])
                })
                break
            except TelegramError as exc:
                if exc.fatal:
                    self.tracer.info(f"ERROR: {exc}")
                    return 3
                if not failures:
                    self.tracer.info(
                        f"{exc} This network may block Telegram: use a hotspot, a VPN or TELEGRAM_PROXY. Trying again "
                        "until it works."
                    )
                failures += 1
                sleep(min(30.0, 5.0 * failures))
            except KeyboardInterrupt:
                return 0
        self.tracer.info(f"@{me.get('username')} is listening. Allowed chats: {sorted(self.allowed) or 'none'}. Ctrl+C stops.")
        worker = threading.Thread(target=self._work, name="worker", daemon=True)
        worker.start()
        self.tasks.put(("recover", self.studio.recover))
        try:
            return self._poll(poll_timeout, max_polls, sleep)
        except KeyboardInterrupt:
            self.tracer.info("Stopping after the current step...")
            return 0
        finally:
            if max_polls is None:
                self._drop_queue()
                self.studio.cancel.set()
            self.tasks.put(None)
            worker.join(timeout=120)

    def _poll(self, poll_timeout: int, max_polls: int | None, sleep: Callable[[float], None]) -> int:
        offset: int | None = None
        failures = polls = 0
        while max_polls is None or polls < max_polls:
            polls += 1
            try:
                updates = self.api.get_updates(offset, poll_timeout)
                failures = 0
            except TelegramError as exc:
                if exc.fatal:
                    self.tracer.info(f"ERROR: {exc} - stopping. (409 = another program uses this token.)")
                    return 3
                failures += 1
                wait = min(60.0, 2.0**failures)
                self.tracer.info(f"{exc} Retrying in {wait:.0f}s")
                sleep(wait)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    self.handle(update)
                except TelegramError as exc:
                    self.tracer.info(f"update {update['update_id']}: {exc}")
        return 0

    def handle(self, update: dict[str, Any]) -> None:
        """Sort one update. Quick things happen here; real work goes to the worker."""
        click = update.get("callback_query")
        message = (click or {}).get("message") if click else update.get("message")
        if not message or "chat" not in message:
            return
        chat = message["chat"]["id"]
        if chat not in self.allowed:
            self.tracer.info(f"ignored chat {chat}: not in TELEGRAM_ALLOWED_CHAT_IDS")
            if not click:
                self.api.send_message(chat, t("private", chat=chat))
            return
        if click:
            self._click(chat, click, message)
            return

        text = (message.get("text") or "").strip()
        voice = message.get("voice") or message.get("audio")
        if text.startswith("/"):
            command = text.split()[0].split("@")[0].lower()
            command = ALIASES.get(command, command)
            if command == "/dayan":
                self._stop(chat)
            else:
                self._enqueue(chat, command, lambda: self.studio.on_command(chat, command), quiet=True)
        elif voice:
            if voice.get("duration", 0) > MAX_VOICE_SECONDS:
                self.api.send_message(chat, t("voice_too_long"))
                return
            self._enqueue(chat, "voice", lambda: self._voice(chat, voice, update["update_id"]))
        elif text:
            self._enqueue(chat, "text", lambda: self.studio.on_text(chat, text))
        else:
            self.api.send_message(chat, t("only_voice_text"))

    def _click(self, chat: int, click: dict[str, Any], message: dict[str, Any]) -> None:
        action, _, approval_id = (click.get("data") or "").partition(":")
        self.api.call("answerCallbackQuery", {"callback_query_id": click["id"]})
        if action not in ("yes", "no", "edit") or not approval_id:
            return
        try:  # remove the buttons; the ledger refuses a second click anyway
            self.api.call("editMessageReplyMarkup", {"chat_id": chat, "message_id": message["message_id"]})
        except TelegramError as exc:
            self.tracer.info(f"buttons not removed: {exc}")
        self._enqueue(chat, f"click {action}", lambda: self.studio.on_decision(chat, approval_id, action), quiet=True)

    def _stop(self, chat: int) -> None:
        dropped = self._drop_queue()
        if self.busy.is_set():
            self.studio.cancel.set()
            self.api.send_message(chat, t("will_stop"))
        else:
            self.api.send_message(chat, t("nothing_running") if not dropped else t("queue_cleared"))

    def _drop_queue(self) -> int:
        dropped = 0
        while True:
            try:
                self.tasks.get_nowait()
                dropped += 1
            except queue.Empty:
                return dropped

    def _enqueue(self, chat: int, label: str, task: Callable[[], None], quiet: bool = False) -> None:
        if self.busy.is_set() and not quiet:
            self.api.send_message(chat, t("queued"))
        if not quiet:
            try:
                self.api.call("sendChatAction", {"chat_id": chat, "action": "typing"}, attempts=1)
            except TelegramError as exc:
                self.tracer.info(f"typing indicator failed: {exc}")
        self.tasks.put((label, task))

    # -- working ----------------------------------------------------------------------------

    def _work(self) -> None:
        while True:
            item = self.tasks.get()
            if item is None:
                return
            label, task = item
            self.studio.cancel.clear()
            self.busy.set()
            try:
                task()
            except Exception as exc:  # the studio has already told the user; keep serving
                self.tracer.info(f"task {label!r} failed: {type(exc).__name__}: {exc}")
            finally:
                self.busy.clear()

    def _voice(self, chat: int, voice: dict[str, Any], update_id: int) -> None:
        suffix = Path(voice.get("file_name") or "voice.oga").suffix or ".oga"
        target = self.inbox / f"{update_id}{suffix}"
        try:
            self.api.download(voice["file_id"], target)
        except TelegramError as exc:
            self.api.send_message(chat, t("voice_download_failed", error=exc))
            return
        try:
            self.studio.on_voice(chat, target)
        finally:
            target.unlink(missing_ok=True)  # the transcript is kept; the recording is not needed
