"""Program messages in Azerbaijani or English (UI_LANGUAGE)."""

from __future__ import annotations

import pytest

from video_agent import texts


def test_both_languages_have_every_message_with_the_same_blanks() -> None:
    import string

    az, en = texts.TEXTS["az"], texts.TEXTS["en"]
    assert az.keys() == en.keys()
    for key in az:
        blanks = [{f for _, f, _, _ in string.Formatter().parse(text) if f} for text in (az[key], en[key])]
        assert blanks[0] == blanks[1], key


def test_unknown_language_is_refused() -> None:
    with pytest.raises(ValueError, match="UI_LANGUAGE"):
        texts.use("fr")


def test_english_approval_card_buttons_and_menu(make_executor, outbox, program_language) -> None:
    from .conftest import plan_args

    program_language.use("en")
    assert [c for c, _ in texts.commands()] == ["new", "stop", "status", "credits", "help"]
    assert texts.t("button.yes") == "✅ Approve"
    ex = make_executor()
    ex.execute("save_plan", plan_args())
    assert outbox.progresses[-1] == "📝 Writing the script"
