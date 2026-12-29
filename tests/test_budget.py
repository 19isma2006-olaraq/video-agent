"""The credit guard. The `ledger` fixture uses limits of 30 overall and 15 per video; the hard ceilings
in budget.py (250 and 40 since 2026-12-23) can only be lowered, never raised, from the environment."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from video_agent.budget import TEST_PHASE_CAP, VIDEO_CAP, BudgetError, Item, Ledger, fingerprint

CHAT = 1
FP = fingerprint(text="hello", voice="a")


def approve(ledger: Ledger, fp: str = FP, quote: float = 1.5, job: str = "job") -> str:
    approval = ledger.request_approval(job, CHAT, fp, "voiceover", quote)
    assert ledger.decide(approval.id, CHAT, approved=True)
    return approval.id


def spend(ledger: Ledger, amount: float, n: int) -> None:
    fp, job = fingerprint(n=n), f"video-{n}"
    approve(ledger, fp, amount, job)
    ledger.settle(ledger.hold(job, fp, amount, "p").id)


def test_hard_cap_cannot_be_raised(tmp_path: Path) -> None:
    assert TEST_PHASE_CAP == 250.0
    assert Ledger(tmp_path / "a.db", cap=500).totals().cap == 250.0
    assert Ledger(tmp_path / "b.db", cap=10).totals().cap == 10.0


def test_nothing_is_spent_without_approval(ledger: Ledger) -> None:
    with pytest.raises(BudgetError, match="not approved"):
        ledger.hold("job", FP, 1.5, "p")
    ledger.request_approval("job", CHAT, FP, "voiceover", 1.5)  # asked, but not answered
    with pytest.raises(BudgetError, match="not approved"):
        ledger.hold("job", FP, 1.5, "p")
    assert ledger.totals().charged == ledger.totals().held == 0


def test_one_yes_per_video_covers_its_redos(ledger: Ledger) -> None:
    """The user's rule since 2026-12-23: a video is approved once; a redo inside it is not asked again."""
    redo = fingerprint(text="hello again", voice="a")
    with pytest.raises(BudgetError, match="no approval from the user"):
        ledger.request_batch("job", CHAT, [Item(redo, "voiceover", 1.5)], auto=True)
    approve(ledger)
    batch = ledger.request_batch("job", CHAT, [Item(redo, "voiceover", 1.5)], auto=True)
    assert batch.status == "approved"
    ledger.settle(ledger.hold("job", redo, 1.5, "p").id)
    with pytest.raises(BudgetError, match="no approval from the user"):  # another video still asks
        ledger.request_batch("other", CHAT, [Item(redo, "voiceover", 1.5)], auto=True)


def test_automatic_approval_keeps_the_limits(ledger: Ledger) -> None:
    approve(ledger)
    with pytest.raises(BudgetError, match="limit per video"):
        ledger.request_batch("job", CHAT, [Item(fingerprint(n=1), "pictures", 15.5)], auto=True)
    batch = ledger.request_batch("job", CHAT, [Item(fingerprint(n=2), "picture", 2)], auto=True)
    with pytest.raises(BudgetError, match="above the approved"):
        ledger.hold("job", fingerprint(n=2), 2.5, "p")
    assert batch.max_credits == 2


def test_rejected_means_no(ledger: Ledger) -> None:
    approval = ledger.request_approval("job", CHAT, FP, "voiceover", 1.5)
    ledger.decide(approval.id, CHAT, approved=False)
    with pytest.raises(BudgetError, match="not approved"):
        ledger.hold("job", FP, 1.5, "p")


def test_changed_text_needs_a_new_approval(ledger: Ledger) -> None:
    approve(ledger)
    with pytest.raises(BudgetError, match="not approved"):
        ledger.hold("job", fingerprint(text="hello!", voice="a"), 1.5, "p")


def test_approval_of_another_job_does_not_count(ledger: Ledger) -> None:
    approve(ledger, job="job-a")
    with pytest.raises(BudgetError, match="not approved"):
        ledger.hold("job-b", FP, 1.5, "p")


def test_higher_price_than_approved_is_blocked(ledger: Ledger) -> None:
    approve(ledger, quote=1.5)
    with pytest.raises(BudgetError, match="above the approved"):
        ledger.hold("job", FP, 1.6, "p")


@pytest.mark.parametrize("quote", [None, 0, -1, float("nan"), float("inf")])
def test_unknown_price_is_blocked(ledger: Ledger, quote: float | None) -> None:
    with pytest.raises(BudgetError, match="price"):
        ledger.request_approval("job", CHAT, FP, "voiceover", quote)
    approve(ledger)
    with pytest.raises(BudgetError, match="price"):
        ledger.hold("job", FP, quote, "p")


def test_total_can_never_pass_thirty(ledger: Ledger) -> None:
    for n in range(14):
        spend(ledger, 2, n)
    assert ledger.totals().charged == 28
    fp = fingerprint(n="last")
    with pytest.raises(BudgetError, match="2 of the lifetime 30"):
        ledger.request_approval("job", CHAT, fp, "voiceover", 2.5)
    spend(ledger, 2, 99)  # exactly 30 is allowed
    assert ledger.totals().remaining == 0
    with pytest.raises(BudgetError):
        ledger.request_approval("job", CHAT, fp, "voiceover", 0.1)


def test_cap_is_checked_again_when_spending(ledger: Ledger) -> None:
    """Two approvals that fit one by one, but not together."""
    first, second = fingerprint(n=1), fingerprint(n=2)
    spend(ledger, 10, 0)
    approve(ledger, first, 12, job="a")
    approve(ledger, second, 12, job="b")
    ledger.hold("a", first, 12, "p")
    with pytest.raises(BudgetError, match="lifetime test budget"):
        ledger.hold("b", second, 12, "p")


def test_one_video_can_never_pass_fifteen(ledger: Ledger, tmp_path: Path) -> None:
    assert VIDEO_CAP == 40 and Ledger(tmp_path / "x.db", video_cap=99).video_cap == 40
    pictures, voice = fingerprint(n="pictures"), fingerprint(n="voice")
    approve(ledger, pictures, 10)
    approve(ledger, voice, 6)  # fits alone, but not after the pictures
    ledger.settle(ledger.hold("job", pictures, 10, "p").id)
    with pytest.raises(BudgetError, match="limit per video"):
        ledger.hold("job", voice, 6, "p")
    with pytest.raises(BudgetError, match="limit per video"):
        ledger.request_approval("job", CHAT, voice, "voiceover", 5.1)
    assert ledger.request_approval("job", CHAT, voice, "voiceover", 5)
    assert ledger.request_approval("other video", CHAT, voice, "voiceover", 6)


def test_batch_is_decided_together_and_each_item_is_used_once(ledger: Ledger) -> None:
    items = [Item(fingerprint(n=n), f"picture {n}", 2) for n in range(3)]
    batch = ledger.request_batch("job", CHAT, items)
    assert batch.max_credits == 6 and batch.description == "picture 0, picture 1, picture 2"
    with pytest.raises(BudgetError, match="not approved"):
        ledger.hold("job", items[0].fingerprint, 2, "p")
    assert ledger.decide(batch.id, CHAT, approved=True)
    for item in items:
        ledger.settle(ledger.hold("job", item.fingerprint, 2, "p").id)
        with pytest.raises(BudgetError, match="not approved"):
            ledger.hold("job", item.fingerprint, 2, "p")
    assert ledger.used_for("job") == 6 and ledger.used_for("other") == 0


def test_batch_total_respects_the_caps(ledger: Ledger) -> None:
    with pytest.raises(BudgetError, match="limit per video"):
        ledger.request_batch("job", CHAT, [Item(fingerprint(n=n), "picture", 4) for n in range(4)])
    with pytest.raises(BudgetError, match="price"):
        ledger.request_batch("job", CHAT, [Item("a", "picture", 1), Item("b", "picture", None)])
    with pytest.raises(BudgetError, match="twice"):
        ledger.request_batch("job", CHAT, [Item("a", "picture", 1), Item("a", "picture", 1)])


def test_old_ledger_file_is_upgraded(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "old.db") as db:
        db.execute(
            "CREATE TABLE approvals (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, chat_id INTEGER NOT NULL, fingerprint TEXT "
            "NOT NULL, description TEXT NOT NULL, max_credits REAL NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL, "
            "decided TEXT)"
        )
    db.close()
    ledger = Ledger(tmp_path / "old.db")
    approve(ledger)
    assert ledger.hold("job", FP, 1.5, "p").quoted == 1.5


def test_double_click_counts_once(ledger: Ledger) -> None:
    approval = ledger.request_approval("job", CHAT, FP, "voiceover", 1.5)
    assert ledger.decide(approval.id, CHAT, approved=True)
    assert ledger.decide(approval.id, CHAT, approved=True) is None
    ledger.settle(ledger.hold("job", FP, 1.5, "p").id)
    with pytest.raises(BudgetError, match="not approved"):  # the approval is used up
        ledger.hold("job", FP, 1.5, "p")
    assert ledger.totals().charged == 1.5


def test_parallel_calls_spend_once(ledger: Ledger) -> None:
    approve(ledger)

    def attempt(_: int) -> bool:
        try:
            ledger.hold("job", FP, 1.5, "p")
            return True
        except BudgetError:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(attempt, range(16))) == 1
    assert ledger.totals().held == 1.5


def test_only_the_same_chat_can_approve(ledger: Ledger) -> None:
    approval = ledger.request_approval("job", CHAT, FP, "voiceover", 1.5)
    assert ledger.decide(approval.id, 999, approved=True) is None


def test_new_request_replaces_the_old_button(ledger: Ledger) -> None:
    old = ledger.request_approval("job", CHAT, FP, "voiceover", 1.5)
    ledger.request_approval("job", CHAT, fingerprint(text="new"), "voiceover", 1.5)
    assert ledger.decide(old.id, CHAT, approved=True) is None


def test_old_approval_request_expires(ledger: Ledger) -> None:
    approval = ledger.request_approval("job", CHAT, FP, "voiceover", 1.5)
    with sqlite3.connect(ledger.path) as db:
        db.execute("UPDATE approvals SET created='2020-01-01T00:00:00+00:00'")
    db.close()
    assert ledger.decide(approval.id, CHAT, approved=True) is None


def test_lost_answer_keeps_credits_and_blocks_a_repeat(ledger: Ledger) -> None:
    approve(ledger)
    held = ledger.hold("job", FP, 1.5, "p")
    ledger.mark_unknown(held.id, "timeout")
    approve(ledger)  # even with a fresh approval
    with pytest.raises(BudgetError, match="paying twice"):
        ledger.hold("job", FP, 1.5, "p")
    assert ledger.totals().held == 1.5


def test_release_gives_credits_back_once(ledger: Ledger) -> None:
    approve(ledger)
    held = ledger.hold("job", FP, 1.5, "p")
    ledger.release(held.id, "refused")
    assert ledger.totals().remaining == 30
    with pytest.raises(BudgetError, match="already closed"):
        ledger.settle(held.id)


def test_counter_survives_a_restart(ledger: Ledger) -> None:
    spend(ledger, 7.5, 1)
    approve(ledger)
    ledger.hold("job", FP, 1.5, "p")
    again = Ledger(ledger.path, ledger.cap)
    assert (again.totals().charged, again.totals().held, again.totals().remaining) == (7.5, 1.5, 21)
    assert len(again.open_spends()) == 1


def test_real_amount_is_booked_when_known(ledger: Ledger) -> None:
    approve(ledger, quote=2)
    assert ledger.settle(ledger.hold("job", FP, 2, "p").id, actual=1.2).actual == 1.2
    assert ledger.totals().charged == 1.2
