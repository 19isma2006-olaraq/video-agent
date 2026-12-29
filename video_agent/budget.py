"""The credit guard: approvals and a lifetime ledger of paid (Higgsfield) spending.

Every rule here holds no matter what the model decides, because the model never touches
this module: tools call it, and a refusal comes back to the model as a tool error.

  * One lifetime total for the whole test phase. Held + charged can never pass the cap.
  * One total per video, on top of that.
  * A spend needs an approval for exactly this content and price. The user gives the first one for a video;
    after that, redos for the same video are approved automatically, inside the same caps (user, 2026-12-23).
  * An approval is used once. Double clicks and repeated calls cannot spend twice.
  * One question to the user may cover several items (a batch). Each item is still its own one-time approval.
  * If the outcome of a paid call is unknown, its credits stay held until it is checked.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

# The user's hard limit for the entire test phase. The environment can lower it, never raise it.
# Raised by the user on 2026-12-21 (was 30 and 15) for 10 to 40+ second videos with Nano Banana Pro pictures,
# again by the user on 2026-12-22 to 150 (94.79 were used), and on 2026-12-23 to 250 (133.07 were used).
TEST_PHASE_CAP = 250.0
VIDEO_CAP = 40.0  # and for one video, pictures and voice together
APPROVAL_TTL = timedelta(hours=24)
EPS = 1e-6

SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL, chat_id INTEGER NOT NULL,
    fingerprint TEXT NOT NULL, description TEXT NOT NULL, max_credits REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','superseded','used')),
    created TEXT NOT NULL, decided TEXT, batch TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS spends (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL, approval_id TEXT NOT NULL UNIQUE,
    fingerprint TEXT NOT NULL, provider TEXT NOT NULL, quoted REAL NOT NULL, actual REAL,
    status TEXT NOT NULL CHECK (status IN ('held','unknown','charged','released')),
    external_id TEXT, note TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, closed TEXT
);
"""


class BudgetError(Exception):
    """A spend is not allowed. The message says why and what can be done instead."""


@dataclass(frozen=True)
class Approval:
    id: str
    job_id: str
    chat_id: int
    fingerprint: str
    description: str
    max_credits: float
    status: str


@dataclass(frozen=True)
class Item:
    """One thing to buy: what it is, and its price in credits."""

    fingerprint: str
    description: str
    quote: float | None


@dataclass(frozen=True)
class Spend:
    id: str
    job_id: str
    fingerprint: str
    provider: str
    quoted: float
    actual: float | None
    status: str
    external_id: str | None


@dataclass(frozen=True)
class Totals:
    cap: float
    charged: float
    held: float

    @property
    def remaining(self) -> float:
        return max(0.0, self.cap - self.charged - self.held)

    def line(self) -> str:
        return f"{self.charged + self.held:g} / {self.cap:g}"


def fingerprint(**content: Any) -> str:
    """Stable hash of exactly what will be bought. Any change needs a new approval."""
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _valid_quote(quote: float | None) -> float:
    if quote is None or not isinstance(quote, (int, float)) or not math.isfinite(quote) or quote <= 0:
        raise BudgetError(
            "The price of this paid action is unknown, so it is blocked. Tell the user; do not retry."
        )
    return float(quote)


class Ledger:
    """SQLite-backed, safe across restarts and threads. One short transaction per operation."""

    def __init__(self, path: Path, cap: float = TEST_PHASE_CAP, video_cap: float = VIDEO_CAP) -> None:
        self.path = path
        self.cap = min(float(cap), TEST_PHASE_CAP)
        self.video_cap = min(float(video_cap), VIDEO_CAP)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._tx() as db:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if "batch" not in {row["name"] for row in db.execute("PRAGMA table_info(approvals)")}:
                db.execute("ALTER TABLE approvals ADD COLUMN batch TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")  # serialise writers: check-and-spend is atomic
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    # -- totals ---------------------------------------------------------------

    def _totals(self, db: sqlite3.Connection) -> Totals:
        row = db.execute(
            "SELECT COALESCE(SUM(CASE WHEN status='charged' THEN actual END), 0) AS charged, "
            "COALESCE(SUM(CASE WHEN status IN ('held','unknown') THEN quoted END), 0) AS held FROM spends"
        ).fetchone()
        return Totals(self.cap, float(row["charged"]), float(row["held"]))

    def _check_caps(self, db: sqlite3.Connection, job_id: str, credits: float) -> None:
        """Refuse anything that would pass the lifetime cap or the cap of this video."""
        left = self._totals(db).remaining
        if credits > left + EPS:
            raise BudgetError(
                f"Blocked by the lifetime test budget: this needs {credits:g} credits, but only {left:g} of the "
                f"lifetime {self.cap:g} are left. Tell the user; do not retry."
            )
        used = self._used(db, job_id)
        if used + credits > self.video_cap + EPS:
            raise BudgetError(
                f"Blocked by the limit per video: {used:g} of {self.video_cap:g} credits are used for this video, and "
                f"this needs {credits:g} more. Find a cheaper way or tell the user."
            )

    @staticmethod
    def _used(db: sqlite3.Connection, job_id: str) -> float:
        return float(db.execute(
            "SELECT COALESCE(SUM(CASE WHEN status='charged' THEN actual WHEN status IN ('held','unknown') THEN quoted "
            "END), 0) FROM spends WHERE job_id=?", (job_id,)
        ).fetchone()[0])

    def used_for(self, job_id: str) -> float:
        """Credits spent or held for one video."""
        with self._tx() as db:
            return self._used(db, job_id)

    def totals(self) -> Totals:
        with self._tx() as db:
            return self._totals(db)

    # -- approvals --------------------------------------------------------------

    def request_approval(
        self, job_id: str, chat_id: int, fp: str, description: str, quote: float | None
    ) -> Approval:
        """Ask for one item."""
        return self.request_batch(job_id, chat_id, [Item(fp, description, quote)])

    def request_batch(self, job_id: str, chat_id: int, items: Sequence[Item], auto: bool = False) -> Approval:
        """Create pending approvals that the user answers with one click. Older pending ones stop being clickable.

        With `auto`, the batch is approved at once, but only if the user has already approved something for this
        same video (the user's rule since 2026-12-23: one approval per video, redos inside it are not asked again).
        The caps are checked either way. Returns the batch: its id is what the button carries, `max_credits` the sum.
        """
        prices = [_valid_quote(item.quote) for item in items]
        if not items or len({item.fingerprint for item in items}) != len(items):
            raise BudgetError("The request is empty or asks for the same thing twice.")
        with self._tx() as db:
            self._check_caps(db, job_id, sum(prices))
            if auto and not self._approved_by_user(db, job_id):
                raise BudgetError("This video has no approval from the user yet, so it cannot be approved automatically.")
            db.execute(
                "UPDATE approvals SET status='superseded', decided=? WHERE job_id=? AND status='pending'",
                (_now(), job_id),
            )
            batch = uuid.uuid4().hex[:8]
            status, decided = ("approved", _now()) if auto else ("pending", None)
            for n, (item, price) in enumerate(zip(items, prices)):
                db.execute(
                    "INSERT INTO approvals (id, job_id, chat_id, fingerprint, description, max_credits, status, "
                    "created, decided, batch) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (f"{batch}-{n}", job_id, chat_id, item.fingerprint, item.description, price, status, _now(),
                     decided, batch),
                )
            return self._batch(db, batch)

    @staticmethod
    def _approved_by_user(db: sqlite3.Connection, job_id: str) -> bool:
        return db.execute(
            "SELECT 1 FROM approvals WHERE job_id=? AND status IN ('approved','used') LIMIT 1", (job_id,)
        ).fetchone() is not None

    def approved_by_user(self, job_id: str) -> bool:
        """The user has said yes to this video at least once."""
        with self._tx() as db:
            return self._approved_by_user(db, job_id)

    def decide(self, batch: str, chat_id: int, approved: bool) -> Approval | None:
        """Record the user's click for the whole batch. Returns None if it was already decided, stale or not theirs."""
        oldest = (datetime.now(timezone.utc) - APPROVAL_TTL).isoformat(timespec="seconds")
        with self._tx() as db:
            changed = db.execute(
                "UPDATE approvals SET status=?, decided=? "
                "WHERE batch=? AND batch<>'' AND chat_id=? AND status='pending' AND created>=?",
                ("approved" if approved else "rejected", _now(), batch, chat_id, oldest),
            ).rowcount
            return self._batch(db, batch) if changed else None

    def supersede_pending(self, job_id: str) -> int:
        """The user answered with words instead of a button: the open request no longer counts."""
        with self._tx() as db:
            return db.execute(
                "UPDATE approvals SET status='superseded', decided=? WHERE job_id=? AND status='pending'",
                (_now(), job_id),
            ).rowcount

    @staticmethod
    def _batch(db: sqlite3.Connection, batch: str) -> Approval:
        rows = db.execute("SELECT * FROM approvals WHERE batch=? ORDER BY rowid", (batch,)).fetchall()
        first = rows[0]
        return Approval(
            batch, first["job_id"], first["chat_id"], first["fingerprint"], ", ".join(r["description"] for r in rows),
            sum(r["max_credits"] for r in rows), first["status"],
        )

    # -- spending -----------------------------------------------------------------

    def hold(self, job_id: str, fp: str, quote: float | None, provider: str) -> Spend:
        """Reserve credits for one paid call. Must succeed BEFORE the provider is contacted."""
        credits = _valid_quote(quote)
        with self._tx() as db:
            open_row = db.execute(
                "SELECT id FROM spends WHERE fingerprint=? AND status IN ('held','unknown')", (fp,)
            ).fetchone()
            if open_row:
                raise BudgetError(
                    "The same paid request is already open and its result is not confirmed yet. "
                    "It will not be sent again, to avoid paying twice. Tell the user."
                )
            approval = db.execute(
                "SELECT * FROM approvals WHERE job_id=? AND fingerprint=? AND status='approved' "
                "ORDER BY decided DESC LIMIT 1",
                (job_id, fp),
            ).fetchone()
            if approval is None:
                raise BudgetError(
                    "The user has not approved exactly this. Call request_approval first; "
                    "an approval for a different version does not count."
                )
            if credits > approval["max_credits"] + EPS:
                raise BudgetError(
                    f"The price is now {credits:g} credits, above the approved "
                    f"{approval['max_credits']:g}. Ask for a new approval."
                )
            self._check_caps(db, job_id, credits)
            spend_id = uuid.uuid4().hex[:12]
            db.execute("UPDATE approvals SET status='used' WHERE id=?", (approval["id"],))
            db.execute(
                "INSERT INTO spends (id, job_id, approval_id, fingerprint, provider, quoted, status, created) "
                "VALUES (?,?,?,?,?,?,'held',?)",
                (spend_id, job_id, approval["id"], fp, provider, credits, _now()),
            )
            return self._spend(db, spend_id)

    @staticmethod
    def _spend(db: sqlite3.Connection, spend_id: str) -> Spend:
        row = db.execute("SELECT * FROM spends WHERE id=?", (spend_id,)).fetchone()
        return Spend(**{k: row[k] for k in Spend.__dataclass_fields__})

    def _close(self, spend_id: str, status: str, note: str, actual: float | None = None) -> Spend:
        closed = None if status == "unknown" else _now()
        with self._tx() as db:
            changed = db.execute(
                "UPDATE spends SET status=?, actual=COALESCE(?, actual), note=?, closed=? "
                "WHERE id=? AND status IN ('held','unknown')",
                (status, actual, note, closed, spend_id),
            ).rowcount
            if changed != 1:
                raise BudgetError(f"Spend {spend_id} is already closed.")
            return self._spend(db, spend_id)

    def set_external_id(self, spend_id: str, external_id: str) -> None:
        """Remember the provider's job id as soon as it exists, so an unknown result can be checked."""
        with self._tx() as db:
            db.execute("UPDATE spends SET external_id=? WHERE id=?", (external_id, spend_id))

    def settle(self, spend_id: str, actual: float | None = None) -> Spend:
        """The call succeeded. Without a confirmed amount, the quoted price is booked."""
        if actual is None:
            with self._tx() as db:
                actual = self._spend(db, spend_id).quoted
        if not math.isfinite(actual) or actual < 0:
            raise BudgetError(f"Invalid charged amount: {actual}")
        return self._close(spend_id, "charged", "", actual)

    def release(self, spend_id: str, reason: str) -> Spend:
        """Give the credits back. Only when the provider proves that nothing was charged."""
        return self._close(spend_id, "released", reason)

    def mark_unknown(self, spend_id: str, reason: str) -> Spend:
        """No clear answer (timeout, crash). The credits stay held: never assume it was free."""
        return self._close(spend_id, "unknown", reason)

    def open_spend(self, fp: str) -> Spend | None:
        """An earlier purchase of exactly this, whose result has not arrived yet."""
        return next((s for s in self.open_spends() if s.fingerprint == fp), None)

    def open_spends(self) -> list[Spend]:
        with self._tx() as db:
            rows = db.execute("SELECT id FROM spends WHERE status IN ('held','unknown') ORDER BY created").fetchall()
            return [self._spend(db, r["id"]) for r in rows]
