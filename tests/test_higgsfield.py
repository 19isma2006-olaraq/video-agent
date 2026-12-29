"""The Higgsfield connection, with a fake command line program. Nothing here can reach the real account."""

from __future__ import annotations

import io
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from video_agent import providers
from video_agent.providers import higgsfield
from video_agent.providers.base import ProviderError
from video_agent.providers.higgsfield import HiggsfieldCli, HiggsfieldImages, HiggsfieldVoice, find_job_id, tagged_text

from .conftest import CHAT, image_args, plan_args
from .test_tools import ok, refused

JOB = "11111111-1111-4111-8111-11111111111{}"


def jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (90, 160), "teal").save(buffer, "JPEG")
    return buffer.getvalue()


class FakeAccount:
    """Answers like `hf`. `trouble` breaks one command in a chosen way."""

    def __init__(self, content: bytes | None = None) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.calls: list[list[str]] = []
        self.trouble: dict[str, Any] = {}
        self.status = "completed"
        self.content = content or jpeg()

    def count(self, command: str) -> int:
        return sum(c[1] == command for c in self.calls)

    def execute(self, args: list[str], timeout: float) -> tuple[int, str, str]:
        self.calls.append(list(args))
        command = args[1]
        trouble = self.trouble.get(command)
        if command == "create" and trouble != "refused":
            params = {k[2:]: v for k, v in zip(args[3::2], args[4::2])}
            if "dialogue" in params:
                params["dialogue"] = json.loads(params["dialogue"])
            self.jobs.append({
                "id": JOB.format(len(self.jobs)), "job_type": args[2], "params": params,
                "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            })
        if trouble == "timeout":
            raise subprocess.TimeoutExpired("hf", timeout)
        if trouble:
            return 4, "", f"Error: {trouble}"
        if command == "create":
            return 0, json.dumps([self.jobs[-1]["id"]]), ""
        if command == "cost":
            return 0, '{"credits": 0.5}', ""
        if command == "list":
            return 0, json.dumps(self.jobs[::-1]), ""
        if command == "get":
            return 0, json.dumps({"status": self.status, "result_url": "https://cdn.test/result"}), ""
        return 0, '{"credits": 600}', ""

    def get(self, url: str, timeout: float) -> Any:
        return SimpleNamespace(status_code=200, content=self.content)


@pytest.fixture
def account() -> FakeAccount:
    return FakeAccount()


@pytest.fixture
def cli(account: FakeAccount, monkeypatch: pytest.MonkeyPatch) -> HiggsfieldCli:
    monkeypatch.setattr(HiggsfieldCli, "_execute", lambda self, args, timeout: account.execute(list(args), timeout))
    ticks = iter(range(0, 10**9, 5))
    return HiggsfieldCli(Path("hf.exe"), sleep=lambda s: None, clock=lambda: float(next(ticks)), http=account)


# -- prices and text --------------------------------------------------------------------------------------


def test_price_comes_from_the_service_and_unknown_means_none(cli: HiggsfieldCli, account: FakeAccount) -> None:
    images = HiggsfieldImages(cli)
    assert images.quote("9:16") == 0.5 == images.quote("9:16")
    assert account.count("cost") == 1 and account.count("create") == 0
    account.trouble["cost"] = "server error"
    assert images.quote("1:1") is None


def test_only_listed_models_can_be_used(cli: HiggsfieldCli) -> None:
    with pytest.raises(ProviderError, match="must be one of"):
        HiggsfieldImages(cli, "seedance_2_5")
    with pytest.raises(ProviderError, match="must be one of"):
        HiggsfieldVoice(cli, "elevenlabs_music_v2")


def test_every_line_carries_its_emotion() -> None:
    lines = [(1, "Kapı çaldı."), (2, "Kimse yoktu."), (3, "Güldü.")]
    assert tagged_text(lines, ["Hushed, tense.", "hushed, tense", "[warm] relieved"]) == (
        "[hushed, tense] Kapı çaldı.\nKimse yoktu.\n[warm relieved] Güldü."
    )


def test_voice_price_includes_the_emotions(cli: HiggsfieldCli, account: FakeAccount) -> None:
    HiggsfieldVoice(cli).quote([(1, "Merhaba.")], "arthur", ["warm"])
    sent = account.calls[-1]
    assert json.loads(sent[sent.index("--dialogue") + 1])[0]["text"] == "[warm] Merhaba."


def test_each_character_speaks_with_its_own_voice() -> None:
    segments = [(1, "Kapı açıldı. Sınav yok!"), (2, "Herkes güldü.")]
    script = [
        (1, "narrator", "Kapı açıldı."), (1, "kerem", "[excited] Sınav yok!"), (1, "kerem", "Gerçekten!"),
        (2, "narrator", "Herkes güldü."),
    ]
    lines = higgsfield.dialogue(segments, ["tense", "warm"], "ainsley", script, {"kerem": "dylan"})
    assert [line["text"] for line in lines] == [
        "[tense] Kapı açıldı.", "[excited] Sınav yok!\nGerçekten!", "[warm] Herkes güldü.",
    ]
    assert [line["voice_id"] for line in lines] == [
        higgsfield.VOICES["ainsley"][0], higgsfield.VOICES["dylan"][0], higgsfield.VOICES["ainsley"][0],
    ]
    with pytest.raises(ProviderError, match="kerem"):
        higgsfield.dialogue(segments, ["tense", "warm"], "ainsley", script, {})


def test_a_character_line_is_cast_recorded_and_shown(make_executor, outbox, cli, account, settings, tmp_path) -> None:
    from video_agent.media import FFmpeg

    tone = tmp_path / "tone.mp3"
    FFmpeg(settings.ffmpeg).run(["-f", "lavfi", "-i", "sine=frequency=300:duration=4", str(tone)])
    account.content = tone.read_bytes()
    ex = make_executor(HiggsfieldVoice(cli))
    plan = plan_args(lines=("Kapı açıldı.\n@kerem: [excited] Sınav yok!", "Herkes güldü."))
    assert ok(ex.execute("save_plan", plan))["speakers"] == ["kerem"]
    order = {"pictures": [], "voice": "ainsley", "speed": 1.0, "note": "?"}
    refused(ex.execute("request_approval", order), "No voice for kerem")
    refused(ex.execute("request_approval", {**order, "cast": [{"speaker": "kerem", "voice": "ainsley"}]}), "share a voice")
    ok(ex.execute("request_approval", {**order, "cast": [{"speaker": "kerem", "voice": "dylan"}]}))
    card = outbox.approvals[-1][1]
    assert "Rəvayətçi — Ainsley" in card and "Kerem — Dylan" in card and "Kerem: [excited] Sınav yok!" in card
    ex.ledger.decide(outbox.approvals[-1][0], CHAT, approved=True)
    ex.pause = None
    refused(ex.execute("generate_voiceover", {"voice": "ainsley", "speed": 1.0, "cast": [
        {"speaker": "kerem", "voice": "benji"}]}), "not approved")  # another voice is another purchase
    ok(ex.execute("generate_voiceover", {"voice": "ainsley", "speed": 1.0, "cast": [{"speaker": "kerem", "voice": "dylan"}]}))
    sent = next(job for job in account.jobs)["params"]["dialogue"]
    assert [line["voice_id"] for line in sent] == [
        higgsfield.VOICES["ainsley"][0], higgsfield.VOICES["dylan"][0], higgsfield.VOICES["ainsley"][0],
    ]
    assert account.count("create") == 1
    stored = ex.job.state["voiceover"]
    assert stored["cast"] == {"kerem": "dylan"} and stored["segments"][0][1] == "Kapı açıldı. Sınav yok!"
    assert ex.job.voiceover_is_current()


@pytest.mark.parametrize("answer", [
    JOB.format(1), [JOB.format(1)], {"id": JOB.format(1)}, [{"id": JOB.format(1)}], {"job_ids": [JOB.format(1)]},
])
def test_job_id_is_found_in_any_answer(answer: Any) -> None:
    assert find_job_id(answer) == JOB.format(1)


# -- buying once ------------------------------------------------------------------------------------------


def test_picture_is_submitted_once_and_its_id_is_reported_first(cli: HiggsfieldCli, account: FakeAccount, tmp_path: Path) -> None:
    seen: list[tuple[str, int]] = []
    made = HiggsfieldImages(cli).generate("a sea", "9:16", tmp_path / "r.jpg", lambda i: seen.append((i, account.count("get"))))
    assert made.data == jpeg() and seen == [(JOB.format(0), 0)]
    create = next(c for c in account.calls if c[1] == "create")
    assert create[2] == "seedream_5_0_flash" and create[create.index("--image") + 1] == str(tmp_path / "r.jpg")


@pytest.mark.parametrize("trouble", ["timeout", "connection reset"])
def test_lost_answer_is_found_in_the_job_list(cli: HiggsfieldCli, account: FakeAccount, trouble: str) -> None:
    account.trouble["create"] = trouble  # the job exists, only the answer is missing
    assert HiggsfieldImages(cli).generate("a sea", "9:16", None).data == jpeg()
    assert account.count("create") == 1


def test_an_older_equal_job_is_not_mistaken_for_the_new_one(cli: HiggsfieldCli, account: FakeAccount) -> None:
    HiggsfieldImages(cli).generate("a sea", "9:16", None)
    account.trouble["create"] = "refused"
    with pytest.raises(ProviderError) as caught:
        HiggsfieldImages(cli).generate("a sea", "9:16", None)
    assert not caught.value.maybe_charged  # looked in the list: nothing new was created


def test_nothing_is_bought_while_the_job_list_is_unreachable(cli: HiggsfieldCli, account: FakeAccount) -> None:
    account.trouble["list"] = "timeout"
    with pytest.raises(ProviderError) as caught:
        HiggsfieldImages(cli).generate("a sea", "9:16", None)
    assert account.count("create") == 0 and not caught.value.maybe_charged


def test_unclear_purchase_keeps_its_credits_on_hold(make_executor, outbox, cli, account, monkeypatch) -> None:
    """The answer gets lost and then the job list cannot be read either: assume that it was bought."""
    ex = approved(make_executor, outbox, cli, images=HiggsfieldImages(cli))
    working = account.execute

    def network_drops_after_create(args: list[str], timeout: float) -> tuple[int, str, str]:
        if account.count("create"):
            account.calls.append(list(args))
            raise subprocess.TimeoutExpired("hf", timeout)
        account.trouble["create"] = "timeout"
        return working(args, timeout)

    account.execute = network_drops_after_create
    refused(ex.execute("generate_image", image_args(1)), "not certain")
    assert ex.ledger.totals().held == 0.5
    account.execute, account.trouble = working, {}
    refused(ex.execute("generate_image", image_args(1)), "paying twice")
    assert account.count("create") == 1


def test_ended_login_is_explained_and_costs_nothing(cli: HiggsfieldCli, account: FakeAccount) -> None:
    account.trouble = {k: "Session expired" for k in ("list", "create", "cost", "status")}
    with pytest.raises(ProviderError) as caught:
        HiggsfieldImages(cli).generate("a sea", "9:16", None)
    assert not caught.value.maybe_charged and account.count("create") == 0
    with pytest.raises(ProviderError, match="sign in again"):
        cli.balance()


# -- together with the ledger --------------------------------------------------------------------------------


def approved(make_executor, outbox, cli: HiggsfieldCli, **services: Any):
    ex = make_executor(services.get("voice"), images=services.get("images"))
    ok(ex.execute("save_plan", plan_args()))
    order = {"pictures": [1] if "images" in services else [], "speed": 1.0, "note": "?",
             "voice": "arthur" if "voice" in services else None}
    ok(ex.execute("request_approval", order))
    ex.ledger.decide(outbox.approvals[-1][0], CHAT, approved=True)
    ex.pause = None
    return ex


def test_late_result_is_collected_without_paying_again(make_executor, outbox, cli, account) -> None:
    ex = approved(make_executor, outbox, cli, images=HiggsfieldImages(cli))
    account.status = "in_progress"
    refused(ex.execute("generate_image", image_args(1)), "already paid for", "without paying again")
    assert ex.ledger.totals().held == 0.5
    account.status = "completed"
    ok(ex.execute("generate_image", image_args(1)))
    assert account.count("create") == 1 and ex.ledger.totals().charged == 0.5 and ex.ledger.totals().held == 0


def test_failed_job_counts_as_spent_and_can_be_ordered_again(make_executor, outbox, cli, account) -> None:
    ex = approved(make_executor, outbox, cli, images=HiggsfieldImages(cli))
    account.status = "nsfw"
    refused(ex.execute("generate_image", image_args(1)), "counted as spent")
    assert ex.ledger.totals().charged == 0.5
    refused(ex.execute("generate_image", image_args(1)), "not approved")
    assert account.count("create") == 1


def test_speed_changes_are_free(make_executor, outbox, cli, account, settings, tmp_path) -> None:
    from video_agent.media import FFmpeg

    tone = tmp_path / "tone.mp3"
    FFmpeg(settings.ffmpeg).run(["-f", "lavfi", "-i", "sine=frequency=300:duration=6", str(tone)])
    account.content = tone.read_bytes()
    ex = approved(make_executor, outbox, cli, voice=HiggsfieldVoice(cli))
    first = ok(ex.execute("generate_voiceover", {"voice": "arthur", "speed": 1.0}))
    faster = ok(ex.execute("generate_voiceover", {"voice": "arthur", "speed": 1.05}))
    assert faster["seconds"] == pytest.approx(first["seconds"] / 1.05, abs=0.15)
    assert account.count("create") == 1 and ex.ledger.totals().charged == 0.5
    refused(ex.execute("generate_voiceover", {"voice": "arthur", "speed": 1.1}), "0.95 and 1.05", "changing the text")
    refused(ex.execute("request_approval", {"pictures": [], "voice": "arthur", "speed": 1.04, "note": "?"}), "paid for")
    ok(ex.execute("save_plan", plan_args(lines=("Başka.", "Bir.", "Metin."))))
    refused(ex.execute("generate_voiceover", {"voice": "arthur", "speed": 1.0}), "not approved")
    ok(ex.execute("save_plan", plan_args()))  # back to the recorded text: the old recording still counts
    ok(ex.execute("generate_voiceover", {"voice": "arthur", "speed": 1.0}))
    assert account.count("create") == 1


def test_a_redo_in_an_approved_video_shows_no_second_card(make_executor, outbox, cli, account, settings, tmp_path) -> None:
    from video_agent.media import FFmpeg

    tone = tmp_path / "tone.mp3"
    FFmpeg(settings.ffmpeg).run(["-f", "lavfi", "-i", "sine=frequency=300:duration=6", str(tone)])
    account.content = tone.read_bytes()
    ex = approved(make_executor, outbox, cli, voice=HiggsfieldVoice(cli))
    ok(ex.execute("generate_voiceover", {"voice": "arthur", "speed": 1.0}))
    cards = len(outbox.approvals)
    ok(ex.execute("save_plan", plan_args(lines=("Başka.", "Bir.", "Metin."))))
    result = ok(ex.execute("request_approval", {"pictures": [], "voice": "arthur", "speed": 1.0, "note": "redo"}))
    assert result["approved"] is True and ex.pause is None and len(outbox.approvals) == cards
    assert outbox.texts[-1].startswith("✅")
    ok(ex.execute("generate_voiceover", {"voice": "arthur", "speed": 1.0}))
    assert account.count("create") == 2 and ex.ledger.totals().charged == 1.0


# -- starting up ------------------------------------------------------------------------------------------------


def test_connection_needs_program_and_login(cli, account, tmp_path: Path) -> None:
    program = tmp_path / "hf.exe"
    assert higgsfield.connect(program) is None
    program.write_bytes(b"")
    assert higgsfield.connect(program) is not None
    account.trouble["status"] = "Not authenticated"
    assert higgsfield.connect(program) is None


def test_agent_gets_the_paid_tools_once_connected(cli, settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from video_agent.prompts import build_system_prompt
    from video_agent.skills import SkillLibrary
    from video_agent.tools import build_schemas

    monkeypatch.setattr(providers, "_higgsfield", lambda program: cli)
    images, voice = providers.build_images(settings), providers.build_voice(settings)
    names = {t["name"] for t in build_schemas(voice, images)}
    assert {"request_approval", "generate_image", "generate_voiceover", "render_video"} <= names
    prompt = build_system_prompt(settings, SkillLibrary(settings.skills_dir), voice, images)
    assert "at most 15 for one video and 30" in prompt and "ainsley" in prompt and "not connected" not in prompt
