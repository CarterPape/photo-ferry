"""Tests for `ledger` — the hash-keyed, retained, per-stage-timestamped store."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

import pytest

from photo_ferry.ledger import Ledger, LedgerEntry, Stage

if TYPE_CHECKING:
    from pathlib import Path

_UTC = datetime.UTC
_DEFAULT_DATE = datetime.date(2024, 6, 15)


def _open(tmp_path: Path) -> Ledger:
    return Ledger.open(tmp_path / "ledger.sqlite")


def _discover(
    ledger: Ledger,
    *,
    content_hash: str = "hash-abc",
    dsc: str = "DSC01234",
    capture_date: datetime.date = _DEFAULT_DATE,
    byte_size: int = 4096,
) -> LedgerEntry:
    return ledger.record_discovery(
        content_hash=content_hash,
        hash_algo="blake2b",
        dsc=dsc,
        capture_date=capture_date,
        byte_size=byte_size,
    )


def test_record_discovery_returns_entry(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        entry = _discover(ledger)
        assert entry.content_hash == "hash-abc"
        assert entry.dsc == "DSC01234"
        assert entry.capture_date == datetime.date(2024, 6, 15)
        assert entry.byte_size == 4096
        assert entry.discovered_at.tzinfo is not None  # stage timestamps are tz-aware UTC
        assert entry.staged_at is None


def test_record_discovery_is_idempotent(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        first = ledger.record_discovery(
            content_hash="h1",
            hash_algo="blake2b",
            dsc="DSC0001",
            capture_date=datetime.date(2024, 6, 15),
            byte_size=10,
            at=datetime.datetime(2024, 6, 15, 12, 0, tzinfo=_UTC),
        )
        # Re-discovering with a different timestamp must NOT overwrite the original row.
        second = ledger.record_discovery(
            content_hash="h1",
            hash_algo="blake2b",
            dsc="DSC0001",
            capture_date=datetime.date(2024, 6, 15),
            byte_size=10,
            at=datetime.datetime(2025, 1, 1, 0, 0, tzinfo=_UTC),
        )
        assert first.discovered_at == second.discovered_at


def test_mark_stage_sets_timestamp(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        _discover(ledger)
        when = datetime.datetime(2024, 6, 16, 9, 30, tzinfo=_UTC)
        ledger.mark_stage("hash-abc", Stage.DESTINATION_VERIFIED, at=when)
        entry = ledger.get_by_hash("hash-abc")
        assert entry is not None
        assert entry.destination_verified_at == when


def test_mark_stage_is_first_write_wins(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        _discover(ledger)
        first = datetime.datetime(2024, 6, 16, 9, 30, tzinfo=_UTC)
        later = datetime.datetime(2024, 6, 16, 10, 0, tzinfo=_UTC)
        ledger.mark_stage("hash-abc", Stage.STAGED, at=first)
        ledger.mark_stage("hash-abc", Stage.STAGED, at=later)  # must be a no-op
        entry = ledger.get_by_hash("hash-abc")
        assert entry is not None
        assert entry.staged_at == first


def test_mark_stage_defaults_to_now(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        _discover(ledger)
        before = datetime.datetime.now(_UTC)
        ledger.mark_stage("hash-abc", Stage.CARD_DELETED)
        entry = ledger.get_by_hash("hash-abc")
        assert entry is not None
        assert entry.card_deleted_at is not None
        assert entry.card_deleted_at >= before


def test_get_by_hash_unknown_returns_none(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        assert ledger.get_by_hash("nope") is None


def test_find_by_dsc_returns_all_matches(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        # Same DSC stem, two different captures — the counter recycled.
        _discover(ledger, content_hash="h-a", capture_date=datetime.date(2024, 6, 15))
        _discover(ledger, content_hash="h-b", capture_date=datetime.date(2024, 8, 1))
        matches = ledger.find_by_dsc("DSC01234")
        assert {e.content_hash for e in matches} == {"h-a", "h-b"}


def test_find_by_dsc_narrows_by_capture_date(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        _discover(ledger, content_hash="h-a", capture_date=datetime.date(2024, 6, 15))
        _discover(ledger, content_hash="h-b", capture_date=datetime.date(2024, 8, 1))
        matches = ledger.find_by_dsc("DSC01234", capture_date=datetime.date(2024, 8, 1))
        assert [e.content_hash for e in matches] == ["h-b"]


def test_find_by_dsc_unknown_returns_empty(tmp_path: Path) -> None:
    with _open(tmp_path) as ledger:
        assert ledger.find_by_dsc("DSC99999") == []


def test_hashes_on_destination_only_counts_verified(tmp_path: Path) -> None:
    date = datetime.date(2024, 6, 15)
    with _open(tmp_path) as ledger:
        _discover(ledger, content_hash="landed", capture_date=date)
        _discover(ledger, content_hash="in-flight", capture_date=date)
        _discover(ledger, content_hash="other-day", capture_date=datetime.date(2024, 6, 16))
        ledger.mark_stage("landed", Stage.DESTINATION_VERIFIED)
        ledger.mark_stage("other-day", Stage.DESTINATION_VERIFIED)
        assert ledger.hashes_on_destination(date) == {"landed"}


def test_rows_are_retained_across_reopen(tmp_path: Path) -> None:
    db = tmp_path / "ledger.sqlite"
    with Ledger.open(db) as ledger:
        _discover(ledger, content_hash="persisted")
    # Re-open the same file — the row (and schema) must still be there.
    with Ledger.open(db) as ledger:
        assert ledger.get_by_hash("persisted") is not None


def test_stage_column_mapping() -> None:
    assert Stage.STAGED.column == "staged_at"
    assert Stage.CARD_DELETED.column == "card_deleted_at"


def test_close_without_context_manager(tmp_path: Path) -> None:
    ledger = _open(tmp_path)
    _discover(ledger)
    ledger.close()
    with pytest.raises(Exception, match="closed"):
        ledger.get_by_hash("hash-abc")
