"""
The thin append-only anomaly log — only what the ledger structurally can't hold.

The retained ledger (`pape-docs/0004`) covers the happy path completely, so this sink records *only* the rare forensic detail the ledger can't: a verify-mismatch's diverging hashes and retry count, a name collision, an unreadable file left behind, and outright errors. It's one JSON object per line over stdlib `logging` + `RotatingFileHandler` — zero extra dependencies, rotation as a precautionary backstop (anomalies are rare by nature). It knows nothing about pump logic and imports nothing from the pumps; `intake` is merely its first caller.

The log directory is **injected** (the `~/Library/Logs/photo-ferry/` resolver belongs to the later `guard`/`config` bite), so this is hermetically testable against a `tmp_path`. The clock is injected too, so each record's `ts` is deterministic under test.
"""

from __future__ import annotations

import datetime
import json
import logging
import uuid
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_LOG_FILENAME = "anomaly.jsonl"
_DEFAULT_MAX_BYTES = 1_048_576  # 1 MiB — rotation is a precautionary backstop, not load-bearing.
_DEFAULT_BACKUP_COUNT = 5


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


@dataclass(frozen=True)
class AnomalySink:
    """
    A handle to the append-only anomaly log; each method appends one JSONL record.

    Construct via `open_anomaly_sink`. Methods cover the four non-redundant events: `verify_mismatch` (the original concrete ask — the two diverging hashes and how many attempts failed), `collision` (a distinct file already at the destination path), `unreadable` (a file with no parseable capture date, left on the card), and `error` (any exception worth a forensic trail). All but `error` log at WARNING; `error` logs at ERROR.
    """

    _logger: logging.Logger
    _handler: RotatingFileHandler
    _now: Callable[[], datetime.datetime]

    def _emit(self, level: int, record: dict[str, object]) -> None:
        """Serialize one record to a single JSON line (sorted keys for determinism)."""
        self._logger.log(level, json.dumps(record, sort_keys=True))

    def verify_mismatch(  # noqa: PLR0913 - each field is a distinct, named forensic fact
        self,
        *,
        path: Path,
        dsc: str,
        target: str,
        src_hash: str,
        dst_hash: str,
        attempts: int,
    ) -> None:
        """Record that a copy never verified after `attempts` tries — the diverging hashes are the whole point."""
        self._emit(
            logging.WARNING,
            {
                "ts": self._now().isoformat(),
                "event": "verify_mismatch",
                "path": str(path),
                "dsc": dsc,
                "target": target,
                "src_hash": src_hash,
                "dst_hash": dst_hash,
                "attempts": attempts,
            },
        )

    def collision(
        self,
        *,
        path: Path,
        dsc: str,
        dst: Path,
        src_hash: str,
        existing_hash: str,
    ) -> None:
        """Record that `dst` already held *distinct* content — the source was left on the card, never overwritten."""
        self._emit(
            logging.WARNING,
            {
                "ts": self._now().isoformat(),
                "event": "collision",
                "path": str(path),
                "dsc": dsc,
                "dst": str(dst),
                "src_hash": src_hash,
                "existing_hash": existing_hash,
            },
        )

    def unreadable(self, *, path: Path) -> None:
        """Record that a file had no parseable capture date and was left on the card."""
        self._emit(
            logging.WARNING,
            {
                "ts": self._now().isoformat(),
                "event": "unreadable",
                "path": str(path),
            },
        )

    def error(self, *, event: str, path: Path | None, detail: str) -> None:
        """Record an error with a short `event` tag and free-text `detail` (path optional)."""
        self._emit(
            logging.ERROR,
            {
                "ts": self._now().isoformat(),
                "event": event,
                "path": str(path) if path is not None else None,
                "detail": detail,
            },
        )

    def close(self) -> None:
        """Detach and close the handler so loggers don't leak across the process (or test suite)."""
        self._logger.removeHandler(self._handler)
        self._handler.close()


def open_anomaly_sink(
    log_dir: Path,
    *,
    max_bytes: int = _DEFAULT_MAX_BYTES,
    backup_count: int = _DEFAULT_BACKUP_COUNT,
    now: Callable[[], datetime.datetime] | None = None,
) -> AnomalySink:
    """
    Open (creating `log_dir` if absent) the JSONL anomaly log under `log_dir/anomaly.jsonl`.

    Each sink gets a **uniquely-named, non-propagating** logger so two sinks never share a handler and records never leak to the root logger. `max_bytes`/`backup_count` configure `RotatingFileHandler`. `now` overrides the clock used for each record's `ts` (defaults to UTC now), keeping records deterministic under test.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_dir / _LOG_FILENAME,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger(f"photo_ferry.anomaly.{uuid.uuid4()}")
    logger.setLevel(logging.WARNING)
    logger.propagate = False
    logger.addHandler(handler)
    return AnomalySink(_logger=logger, _handler=handler, _now=now or _utcnow)
