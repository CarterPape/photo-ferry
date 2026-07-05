"""Tests for `anomaly` — the thin append-only JSONL sink for rare forensic events."""

from __future__ import annotations

import datetime
import json
from typing import TYPE_CHECKING

from photo_ferry.anomaly import open_anomaly_sink

if TYPE_CHECKING:
    from pathlib import Path

_FIXED = datetime.datetime(2024, 6, 15, 12, 0, tzinfo=datetime.UTC)


def _clock() -> datetime.datetime:
    return _FIXED


def _records(log_dir: Path) -> list[dict[str, object]]:
    text = (log_dir / "anomaly.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def test_verify_mismatch_record(tmp_path: Path) -> None:
    sink = open_anomaly_sink(tmp_path, now=_clock)
    sink.verify_mismatch(
        path=tmp_path / "DSC01234.ARW",
        dsc="DSC01234",
        target="destination",
        src_hash="aaa",
        dst_hash="bbb",
        attempts=3,
    )
    sink.close()
    (record,) = _records(tmp_path)
    assert record == {
        "ts": _FIXED.isoformat(),
        "event": "verify_mismatch",
        "path": str(tmp_path / "DSC01234.ARW"),
        "dsc": "DSC01234",
        "target": "destination",
        "src_hash": "aaa",
        "dst_hash": "bbb",
        "attempts": 3,
    }


def test_collision_record(tmp_path: Path) -> None:
    sink = open_anomaly_sink(tmp_path, now=_clock)
    sink.collision(
        path=tmp_path / "DSC0001.ARW",
        dsc="DSC0001",
        dst=tmp_path / "out" / "DSC0001.ARW",
        src_hash="src",
        existing_hash="existing",
    )
    sink.close()
    (record,) = _records(tmp_path)
    assert record["event"] == "collision"
    assert record["existing_hash"] == "existing"
    assert record["dst"] == str(tmp_path / "out" / "DSC0001.ARW")


def test_unreadable_record(tmp_path: Path) -> None:
    sink = open_anomaly_sink(tmp_path, now=_clock)
    sink.unreadable(path=tmp_path / "DSC9999.ARW")
    sink.close()
    (record,) = _records(tmp_path)
    assert record == {
        "ts": _FIXED.isoformat(),
        "event": "unreadable",
        "path": str(tmp_path / "DSC9999.ARW"),
    }


def test_error_record_with_and_without_path(tmp_path: Path) -> None:
    sink = open_anomaly_sink(tmp_path, now=_clock)
    sink.error(event="copy_failed", path=tmp_path / "DSC0001.ARW", detail="disk full")
    sink.error(event="ledger_error", path=None, detail="locked")
    sink.close()
    with_path, without_path = _records(tmp_path)
    assert with_path == {
        "ts": _FIXED.isoformat(),
        "event": "copy_failed",
        "path": str(tmp_path / "DSC0001.ARW"),
        "detail": "disk full",
    }
    assert without_path["path"] is None


def test_log_dir_is_created_if_absent(tmp_path: Path) -> None:
    nested = tmp_path / "Logs" / "photo-ferry"
    sink = open_anomaly_sink(nested, now=_clock)
    sink.unreadable(path=tmp_path / "DSC0001.ARW")
    sink.close()
    assert (nested / "anomaly.jsonl").is_file()


def test_rotation_creates_backup(tmp_path: Path) -> None:
    # Tiny max_bytes forces the RotatingFileHandler to roll over within a few writes.
    sink = open_anomaly_sink(tmp_path, max_bytes=200, backup_count=3, now=_clock)
    for _ in range(20):
        sink.unreadable(path=tmp_path / "DSC0001.ARW")
    sink.close()
    assert (tmp_path / "anomaly.jsonl.1").is_file()


def test_two_sinks_do_not_share_a_handler(tmp_path: Path) -> None:
    first = open_anomaly_sink(tmp_path / "a", now=_clock)
    second = open_anomaly_sink(tmp_path / "b", now=_clock)
    first.unreadable(path=tmp_path / "DSC0001.ARW")
    first.close()
    second.close()
    # The second sink's log must stay empty — the two sinks never crossed handlers.
    assert not (tmp_path / "b" / "anomaly.jsonl").read_text(encoding="utf-8")


def test_close_removes_handler(tmp_path: Path) -> None:
    sink = open_anomaly_sink(tmp_path, now=_clock)
    sink.close()
    assert sink._logger.handlers == []


def test_default_clock_stamps_utc_now(tmp_path: Path) -> None:
    # No injected clock — the sink falls back to a real tz-aware UTC timestamp.
    before = datetime.datetime.now(datetime.UTC)
    sink = open_anomaly_sink(tmp_path)
    sink.unreadable(path=tmp_path / "DSC0001.ARW")
    sink.close()
    (record,) = _records(tmp_path)
    stamped = datetime.datetime.fromisoformat(str(record["ts"]))
    assert stamped.tzinfo is not None
    assert stamped >= before
