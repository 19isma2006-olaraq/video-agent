"""Tools enforce the rules whatever the model decides, and explain every refusal."""

from __future__ import annotations

import json
from typing import Any

import pytest

from video_agent.jobs import WAITING_APPROVAL, WAITING_USER
from video_agent.providers.base import ProviderError
from video_agent.tools import NEW_PROJECT, build_schemas

from .conftest import CHAT, LINES, VOICE, FakeVoice, PaidImages, image_args, plan_args, render_args


def ok(result: Any) -> dict[str, Any]:
    assert not result.is_error, result.content
    return json.loads(result.content)


def refused(result: Any, *words: str) -> str:
    assert result.is_error and result.content.startswith("ERROR:"), result.content
    for word in words:
        assert word in result.content, result.content
    return result.content


# -- schemas ---------------------------------------------------------------------------------


def test_schemas_are_strict() -> None:
    def check(schema: dict[str, Any]) -> None:
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False
            assert set(schema["properties"]) - set(schema["required"]) <= {"cast"}  # the only optional field
            for child in schema["properties"].values():
                check(child)
        if "items" in schema:
            check(schema["items"])

    for voice in (FakeVoice(), FakeVoice(paid=True, dialogue=True)):
        for tool in build_schemas(voice):
            check(tool["input_schema"])
    with_cast = {t["name"] for t in build_schemas(FakeVoice(paid=True, dialogue=True)) if "cast" in t["input_schema"]["properties"]}
    assert with_cast == {"request_approval", "generate_voiceover"}
    assert not any("cast" in t["input_schema"]["properties"] for t in build_schemas(FakeVoice(paid=True)))


def test_approval_tool_exists_only_for_paid_services() -> None:
    free = {t["name"] for t in build_schemas(FakeVoice())}
    paid = {t["name"] for t in build_schemas(FakeVoice(paid=True))}
    assert paid - free == {"request_approval"}
    assert "request_approval" in {t["name"] for t in build_schemas(FakeVoice(), PaidImages())}


def test_bad_input_is_explained(make_executor) -> None:
    ex = make_executor()
    refused(ex.execute("no_such_tool", {}), "Available")
    refused(ex.execute("generate_image", {"scene": "one"}), "Invalid input")
    refused(ex.execute("generate_image", image_args(1)), "save_plan")


# -- plan and pictures ---------------------------------------------------------------------------


def test_plan_is_saved_and_timed(make_executor) -> None:
    ex = make_executor()
    result = ok(ex.execute("save_plan", plan_args()))
    assert result["scenes"] == 3 and result["scenes_without_picture"] == [1, 2, 3]
    assert 4 < result["estimated_seconds"] < 7


@pytest.mark.parametrize("change, word", [
    ({"scenes": []}, "1 to 16"),
    ({"scenes": [{"scene": 1, "narration": "a", "delivery": "calm", "visual": "v", "hold_seconds": 0, "dramatic_pause": False}] * 2}, "unique"),
    ({"scenes": [{"scene": 1, "narration": " ", "delivery": "calm", "visual": "v", "hold_seconds": 0, "dramatic_pause": False}]}, "silent"),
    ({"scenes": [{"scene": 1, "narration": "a" * 1500, "delivery": "calm", "visual": "v", "hold_seconds": 0, "dramatic_pause": False}]}, "limit"),
    ({"characters": [{"name": "two words", "description": "x"}]}, "one-word"),
])
def test_bad_plans_are_refused(make_executor, change: dict, word: str) -> None:
    refused(make_executor().execute("save_plan", plan_args(**change)), word)


def test_style_and_character_text_are_added_word_for_word(make_executor) -> None:
    ex = make_executor()
    ok(ex.execute("save_plan", plan_args()))
    ok(ex.execute("generate_image", image_args(1, "[keeper] climbs the stairs")))
    ok(ex.execute("generate_image", image_args(2, "[Keeper] looks at the sea", reference=1)))
    first, second = (ex.job.state["images"][n]["prompt"] for n in ("1", "2"))
    for prompt in (first, second):
        assert "an old man with a white beard and a yellow raincoat" in prompt
        assert prompt.endswith("Style: painterly, large clean shapes")
    assert second.startswith("Match the reference image")
    refused(ex.execute("generate_image", image_args(1, "[captain] on deck, medium shot")), "captain", "keeper")


def test_new_version_keeps_the_old_file(make_executor) -> None:
    ex = make_executor()
    ok(ex.execute("save_plan", plan_args()))
    ok(ex.execute("generate_image", image_args(1)))
    assert ok(ex.execute("generate_image", image_args(1)))["version"] == 2
    assert len(list((ex.job.dir / "images").glob("scene01_*.jpg"))) == 2


def test_image_limit_per_run(make_executor) -> None:
    ex = make_executor(max_images_per_run=2)
    ok(ex.execute("save_plan", plan_args()))
    results = ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3)])
    assert sum(r.is_error for r in results) == 1
    refused(next(r for r in results if r.is_error), "limit of 2")


def test_inspecting_returns_one_sheet(make_executor) -> None:
    ex = make_executor()
    ok(ex.execute("save_plan", plan_args()))
    ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3)])
    result = ex.execute("inspect_images", {"scenes": [1, 2, 3]})
    assert len(result.images) == 1 and ex.job.path(result.images[0]).exists()
    assert set(ok(result)["measurements"]) == {"1", "2", "3"}


# -- free voice -----------------------------------------------------------------------------------


def test_same_voiceover_is_not_recorded_twice(make_executor) -> None:
    voice = FakeVoice()
    ex = make_executor(voice)
    ok(ex.execute("save_plan", plan_args()))
    first = ok(ex.execute("generate_voiceover", VOICE))
    assert [t["scene"] for t in first["scene_times"]] == [1, 2, 3]
    assert ok(ex.execute("generate_voiceover", VOICE))["reused"] is True
    ok(ex.execute("save_plan", plan_args(title="Other title")))  # the narration is unchanged
    assert ok(ex.execute("generate_voiceover", VOICE))["reused"] is True
    assert voice.calls == 1


def test_voice_must_speak_the_language(make_executor) -> None:
    ex = make_executor()
    ok(ex.execute("save_plan", plan_args()))
    refused(ex.execute("generate_voiceover", {"voice": "en-voice", "speed": 1.0}), "tr-voice")
    refused(ex.execute("generate_voiceover", {"voice": "tr-voice", "speed": 2.0}), "0.8")


def test_stretching_a_recording_is_kept_small(make_executor) -> None:
    ex = make_executor(FakeVoice(native_speed=False))
    ok(ex.execute("save_plan", plan_args()))
    refused(ex.execute("generate_voiceover", {"voice": "tr-voice", "speed": 1.1}), "0.95 and 1.05", "changing the text")
    ok(ex.execute("generate_voiceover", {"voice": "tr-voice", "speed": 1.05}))
    assert "0.95 to 1.05" in str(build_schemas(FakeVoice(native_speed=False)))


CHARACTER_LINES = ("Kapı açıldı.\n@kerem: [excited] Sınav yok!", "[whispers] Herkes sustu.", "@elif: Gerçekten mi?")


def test_speaker_marks_and_voice_tags_are_not_heard_or_shown(make_executor) -> None:
    from video_agent.jobs import narration_lines, spoken

    assert narration_lines("Kapı açıldı.\n@Kerem: [excited] Sınav  yok!") == [
        ("narrator", "Kapı açıldı."), ("kerem", "[excited] Sınav yok!"),
    ]
    assert spoken("Kapı açıldı.\n@kerem: [excited] Sınav yok! [laughs]") == "Kapı açıldı. Sınav yok!"
    ex = make_executor()
    plain = ok(ex.execute("save_plan", plan_args(lines=("Kapı açıldı. Sınav yok!", "Herkes sustu.", "Gerçekten mi?"))))
    marked = ok(ex.execute("save_plan", plan_args(lines=CHARACTER_LINES)))
    # marks and tags are not read out, but every change of speaker and every [laughs] costs time
    assert plain["estimated_seconds"] < marked["estimated_seconds"] < plain["estimated_seconds"] + 1
    assert marked["speakers"] == ["kerem", "elif"]
    assert ex.job.segments()[0] == (1, "Kapı açıldı. Sınav yok!")
    assert ex.job.script() == "Kapı açıldı.\nKerem: [excited] Sınav yok!\n[whispers] Herkes sustu.\nElif: Gerçekten mi?"


@pytest.mark.parametrize("line, word", [("@Kerem Bey: Merhaba", "speaker line"), ("[laughs]", "only voice tags")])
def test_broken_speaker_lines_are_refused(make_executor, line: str, word: str) -> None:
    refused(make_executor().execute("save_plan", plan_args(lines=(line, "İki.", "Üç."))), word)


def test_characters_need_their_own_voices(make_executor) -> None:
    voice = FakeVoice(dialogue=True)
    ex = make_executor(voice)
    ok(ex.execute("save_plan", plan_args(lines=CHARACTER_LINES)))
    refused(ex.execute("generate_voiceover", VOICE), "No voice for kerem, elif")
    cast = [{"speaker": "@Kerem", "voice": "tr-boy"}, {"speaker": "elif", "voice": "tr-boy"}]
    refused(ex.execute("generate_voiceover", {**VOICE, "cast": cast}), "share a voice")
    cast[1]["voice"] = "en-voice"
    refused(ex.execute("generate_voiceover", {**VOICE, "cast": cast}), "does not speak tr")
    cast[1]["voice"] = "tr-girl"
    ok(ex.execute("generate_voiceover", {**VOICE, "cast": cast}))
    assert voice.extras["cast"] == {"kerem": "tr-boy", "elif": "tr-girl"}
    assert voice.extras["script"][1] == (1, "kerem", "[excited] Sınav yok!")
    assert ex.job.state["voiceover"]["cast"] == {"kerem": "tr-boy", "elif": "tr-girl"}


def test_a_single_voice_service_gets_plain_words(make_executor) -> None:
    voice = FakeVoice()  # FakeVoice fails the test if it receives a script or cast
    ex = make_executor(voice)
    ok(ex.execute("save_plan", plan_args(lines=CHARACTER_LINES)))
    ok(ex.execute("generate_voiceover", VOICE))
    assert voice.calls == 1 and voice.extras == {}


def test_plain_narration_keeps_the_fingerprint_of_earlier_recordings(make_executor) -> None:
    from video_agent.budget import fingerprint

    ex = make_executor(FakeVoice(dialogue=True))
    ok(ex.execute("save_plan", plan_args()))
    old = fingerprint(
        provider="fake", voice="tr-voice", segments=ex.job.segments(), deliveries=ex.job.deliveries(), speed=1.0
    )
    assert ex._voice_request(VOICE).fingerprint == old
    ok(ex.execute("save_plan", plan_args(lines=("Fırtına köprüyü yıktı. [sighs]", *LINES[1:]))))
    assert ex._voice_request(VOICE).fingerprint != old  # a tag changes the performance, so it is a new recording


def test_every_spoken_line_needs_an_emotion(make_executor) -> None:
    voice = FakeVoice()
    ex = make_executor(voice)
    plan = plan_args()
    plan["scenes"][1]["delivery"] = " "
    refused(ex.execute("save_plan", plan), "Scene 2", "emotion")
    plan["scenes"][1]["delivery"] = "hushed, close to tears"
    ok(ex.execute("save_plan", plan))
    ok(ex.execute("generate_voiceover", VOICE))
    assert voice.deliveries == ["tense, level 1", "hushed, close to tears", "tense, level 3"]
    plan["scenes"][1]["delivery"] = "proud"  # same words, other emotion: a new recording is needed
    assert "no longer matches" in ok(ex.execute("save_plan", plan))["note"]
    assert ok(ex.execute("generate_voiceover", VOICE))["reused"] is False


# -- paid voice: the part that protects the user's credits ---------------------------------------------


def paid_setup(make_executor, **voice: Any):
    provider = FakeVoice(paid=True, **voice)
    ex = make_executor(provider)
    ok(ex.execute("save_plan", plan_args()))
    return ex, provider


def ask(ex) -> str:
    ok(ex.execute("request_approval", {"pictures": [], **VOICE, "note": "Ses için izin gerekiyor."}))
    return ex.outbox.approvals[-1][0]


def test_paid_voice_without_approval_never_reaches_the_provider(make_executor) -> None:
    ex, provider = paid_setup(make_executor)
    refused(ex.execute("generate_voiceover", VOICE), "not approved")
    ask(ex)
    refused(ex.execute("generate_voiceover", VOICE), "not approved")
    assert provider.calls == 0 and ex.ledger.totals().charged == 0


def test_request_shows_exact_text_and_price_and_pauses(make_executor) -> None:
    ex, _ = paid_setup(make_executor)
    ask(ex)
    message = ex.outbox.approvals[0][1]
    assert all(line in message for line in LINES)
    assert "1.5 kredit" in message and "0 / 30" in message
    assert ex.pause == WAITING_APPROVAL


def test_approved_voice_is_charged_once(make_executor) -> None:
    ex, provider = paid_setup(make_executor)
    ex.ledger.decide(ask(ex), CHAT, approved=True)
    ok(ex.execute("generate_voiceover", VOICE))
    assert ok(ex.execute("generate_voiceover", VOICE))["reused"] is True
    refused(ex.execute("request_approval", {"pictures": [], **VOICE, "note": "x"}), "already exists")
    assert provider.calls == 1 and ex.ledger.totals().charged == 1.5
    assert any("1.5 / 30" in t for t in ex.outbox.texts)


def test_text_changed_after_approval_is_blocked(make_executor) -> None:
    ex, provider = paid_setup(make_executor)
    ex.ledger.decide(ask(ex), CHAT, approved=True)
    ok(ex.execute("save_plan", plan_args(lines=(*LINES[:2], "Başka bir son."))))
    refused(ex.execute("generate_voiceover", VOICE), "not approved")
    refused(ex.execute("generate_voiceover", {"voice": "tr-voice", "speed": 1.1}), "not approved")
    assert provider.calls == 0


def test_unknown_price_blocks_the_request(make_executor) -> None:
    ex, provider = paid_setup(make_executor, price=None)
    refused(ex.execute("request_approval", {"pictures": [], **VOICE, "note": "x"}), "price")
    assert not ex.outbox.approvals and provider.calls == 0


def test_too_expensive_request_is_never_shown(make_executor) -> None:
    ex, _ = paid_setup(make_executor, price=31)
    refused(ex.execute("request_approval", {"pictures": [], **VOICE, "note": "x"}), "30")
    assert not ex.outbox.approvals


def test_lost_answer_is_not_paid_twice(make_executor) -> None:
    ex, provider = paid_setup(make_executor)
    ex.ledger.decide(ask(ex), CHAT, approved=True)
    provider.fail = ProviderError("No answer.", maybe_charged=True)
    refused(ex.execute("generate_voiceover", VOICE), "not certain")
    provider.fail = None
    ex.ledger.decide(ask(ex), CHAT, approved=True)
    refused(ex.execute("generate_voiceover", VOICE), "paying twice")
    assert provider.calls == 1 and ex.ledger.totals().held == 1.5
    assert ex.ledger.open_spends()[0].external_id == "ext-1"


def test_crash_during_a_paid_call_keeps_the_hold(make_executor) -> None:
    ex, provider = paid_setup(make_executor)
    ex.ledger.decide(ask(ex), CHAT, approved=True)
    provider.fail = RuntimeError("power cut")
    with pytest.raises(RuntimeError):
        ex.execute("generate_voiceover", VOICE)
    assert ex.ledger.totals().held == 1.5


def test_confirmed_refusal_releases_the_credits(make_executor) -> None:
    ex, provider = paid_setup(make_executor)
    ex.ledger.decide(ask(ex), CHAT, approved=True)
    provider.fail = ProviderError("Rejected.")
    refused(ex.execute("generate_voiceover", VOICE), "Nothing was charged")
    assert ex.ledger.totals().remaining == 30


# -- paid pictures and one approval for the whole video ---------------------------------------------------


def paid_video(make_executor, price: float | None = 0.5, voice_price: float = 2):
    images, voice = PaidImages(price), FakeVoice(paid=True, price=voice_price)
    ex = make_executor(voice, images=images)
    ok(ex.execute("save_plan", plan_args()))
    return ex, images, voice


def order(ex, pictures=(1, 2, 3), voice: str | None = "tr-voice"):
    return ex.execute("request_approval", {"pictures": list(pictures), "voice": voice, "speed": 1.0, "note": "Onay?"})


def test_paid_picture_without_approval_never_reaches_the_provider(make_executor) -> None:
    ex, images, _ = paid_video(make_executor)
    refused(ex.execute("generate_image", image_args(1)), "not approved")
    ok(order(ex))
    refused(ex.execute("generate_image", image_args(1)), "not approved")  # asked, not answered
    assert images.calls == 0 and ex.ledger.totals().charged == 0


def test_one_click_covers_pictures_and_voice_once(make_executor, outbox) -> None:
    ex, images, voice = paid_video(make_executor)
    assert ok(order(ex))["credits"] == 3.5
    message = outbox.approvals[0][1]
    assert "3 şəkil" in message and "1.5 kredit" in message and "Cəmi qiymət: 3.5 kredit" in message
    assert all(line in message for line in LINES) and "0 / 15" in message and "0 / 30" in message
    assert ex.ledger.decide(outbox.approvals[0][0], CHAT, approved=True).max_credits == 3.5
    ex.pause = None
    assert not any(r.is_error for r in ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3)]))
    assert len(outbox.texts) == 1 and "1.5 / 15" in outbox.texts[0]  # one notice for the group
    ok(ex.execute("generate_voiceover", VOICE))
    assert ex.ledger.totals().charged == 3.5 and (images.calls, voice.calls) == (3, 1)
    refused(ex.execute("generate_image", image_args(2)), "not approved")  # a new version costs again
    assert images.calls == 3


def test_approval_covers_only_the_named_scenes(make_executor, outbox) -> None:
    ex, images, _ = paid_video(make_executor)
    ok(order(ex, pictures=[1], voice=None))
    ex.ledger.decide(outbox.approvals[0][0], CHAT, approved=True)
    refused(ex.execute("generate_image", image_args(2)), "not approved")
    refused(ex.execute("generate_voiceover", VOICE), "not approved")
    ex.pause = None
    results = ex.execute_all([("generate_image", image_args(1))] * 4)
    assert sum(not r.is_error for r in results) == 1 and images.calls == 1
    assert ex.ledger.totals().charged == 0.5


def test_leftover_approval_cannot_buy_a_new_version(make_executor, outbox) -> None:
    ex, images, _ = paid_video(make_executor)
    for _ in range(2):  # approved twice, for the same first version
        ok(order(ex, pictures=[1], voice=None))
        ex.ledger.decide(outbox.approvals[-1][0], CHAT, approved=True)
    ok(ex.execute("generate_image", image_args(1)))
    refused(ex.execute("generate_image", image_args(1)), "not approved")
    assert images.calls == 1


def test_orders_above_the_video_limit_are_never_shown(make_executor, outbox) -> None:
    ex, _, _ = paid_video(make_executor, price=4.5)
    refused(order(ex), "limit per video")  # 3 x 4.5 + 2 = 15.5
    ok(order(ex, voice=None))  # 13.5 fits
    assert len(outbox.approvals) == 1


def test_unknown_picture_price_blocks_the_order(make_executor, outbox) -> None:
    ex, images, _ = paid_video(make_executor, price=None)
    refused(order(ex), "price")
    assert not outbox.approvals and images.calls == 0


def test_bad_orders_are_explained(make_executor, outbox) -> None:
    ex, _, _ = paid_video(make_executor)
    refused(order(ex, pictures=[], voice=None), "Name the pictures")
    refused(order(ex, pictures=[1, 1]), "twice")
    refused(order(ex, pictures=[9]), "not in the plan")
    free = make_executor(FakeVoice(paid=True))
    ok(free.execute("save_plan", plan_args()))
    refused(order(free), "Pictures are free")
    assert not outbox.approvals


def test_lost_picture_is_not_paid_twice(make_executor, outbox) -> None:
    ex, images, _ = paid_video(make_executor)
    for _ in range(2):
        ok(order(ex, pictures=[1], voice=None))
        ex.ledger.decide(outbox.approvals[-1][0], CHAT, approved=True)
        images.fail = ProviderError("No answer.", maybe_charged=True)
        result = ex.execute("generate_image", image_args(1))
        images.fail = None
    refused(result, "paying twice")
    assert images.calls == 1 and ex.ledger.totals().held == 0.5
    assert ex.ledger.open_spends()[0].external_id == "img-1"


# -- editing and delivery -------------------------------------------------------------------------------


def test_render_needs_pictures_and_a_matching_voice(make_executor) -> None:
    ex = make_executor()
    ok(ex.execute("save_plan", plan_args()))
    refused(ex.execute("render_video", render_args()), "no picture")
    ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3)])
    refused(ex.execute("render_video", render_args()), "no voiceover")
    ok(ex.execute("generate_voiceover", VOICE))
    refused(ex.execute("render_video", render_args(2)), "exactly once")
    refused(ex.execute("render_video", render_args(music="song.mp3")), "No such track")
    ok(ex.execute("save_plan", plan_args(lines=("Yeni metin.", *LINES[1:]))))
    refused(ex.execute("render_video", render_args()), "does not match")


def test_full_edit_is_checked_by_the_program_before_delivery(make_executor, outbox) -> None:
    ex = make_executor()
    ok(ex.execute("save_plan", plan_args()))
    ex.execute_all([("generate_image", image_args(n)) for n in (1, 2, 3)])
    ok(ex.execute("generate_voiceover", VOICE))
    rendered = ex.execute("render_video", render_args())
    made = ok(rendered)
    assert made["passed"] and len(rendered.images) == 1  # the checks ran inside render_video, not by choice
    send = {"kind": "video", "text": "Hazır", "render_id": made["render_id"], "scenes": None}
    checked = ex.execute("inspect_video", {"render_id": made["render_id"]})
    report = ok(checked)
    assert report["passed"], report
    assert report["size"] == "1080x1920" and len(checked.images) == 1
    assert abs(report["duration_seconds"] - made["seconds"]) < 0.2
    ok(ex.execute("send_to_user", send))
    assert outbox.videos[0][1] == "Hazır"


def test_failed_check_blocks_delivery(make_executor, outbox) -> None:
    ex = make_executor()
    ex.job.state["renders"].append({
        "id": "r1", "file": "renders/r1.mp4", "seconds": 5, "sent": False, "edit": {}, "timeline": [],
        "report": {"failures": ["1 black section(s) longer than 0.4s"]},
    })
    refused(ex.execute("send_to_user", {"kind": "video", "text": "", "render_id": "r1", "scenes": None}), "black")
    assert not outbox.videos


# -- pausing ----------------------------------------------------------------------------------------------


def test_nothing_runs_after_a_question(make_executor) -> None:
    ex = make_executor()
    ok(ex.execute("save_plan", plan_args()))
    results = ex.execute_all([
        ("ask_user", {"question": "Hangi deniz feneri?"}),
        ("generate_image", image_args(1)), ("generate_image", image_args(2)),
    ])
    assert ex.pause == WAITING_USER and not results[0].is_error
    assert all("paused" in r.content for r in results[1:])
    assert ex.job.state["images"] == {}


def test_new_project_needs_an_old_one(make_executor) -> None:
    ex = make_executor()
    assert ok(ex.execute("start_new_project", {"reason": "x"}))["already_new"] and ex.pause is None  # nothing failed
    ok(ex.execute("save_plan", plan_args()))
    ok(ex.execute("start_new_project", {"reason": "different topic"}))
    assert ex.pause == NEW_PROJECT
