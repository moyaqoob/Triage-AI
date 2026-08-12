"""Lightweight ticket metadata store (status, timestamps) alongside LangGraph checkpoints."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TicketRecord:
    ticket_id: str
    status: str
    description: str
    affected_service: str
    idempotency_key: str | None
    created_at: str
    updated_at: str
    result_json: str

    @property
    def result(self) -> dict[str, Any]:
        return json.loads(self.result_json) if self.result_json else {}


class TicketStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    description TEXT NOT NULL,
                    affected_service TEXT NOT NULL,
                    idempotency_key TEXT UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    result_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )

    def create(
        self,
        *,
        ticket_id: str,
        description: str,
        affected_service: str,
        idempotency_key: str | None,
        status: str = "RUNNING",
    ) -> TicketRecord:
        now = _utcnow()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO tickets (
                    ticket_id, status, description, affected_service,
                    idempotency_key, created_at, updated_at, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '{}')
                """,
                (
                    ticket_id,
                    status,
                    description,
                    affected_service,
                    idempotency_key,
                    now,
                    now,
                ),
            )
        return TicketRecord(
            ticket_id=ticket_id,
            status=status,
            description=description,
            affected_service=affected_service,
            idempotency_key=idempotency_key,
            created_at=now,
            updated_at=now,
            result_json="{}",
        )

    def get(self, ticket_id: str) -> TicketRecord | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
        return self._row(row) if row else None

    def get_by_idempotency_key(self, key: str) -> TicketRecord | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE idempotency_key = ?",
                (key,),
            ).fetchone()
        return self._row(row) if row else None

    def update(
        self,
        ticket_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        with self._conn() as conn:
            if result is None:
                conn.execute(
                    "UPDATE tickets SET status = ?, updated_at = ? WHERE ticket_id = ?",
                    (status, _utcnow(), ticket_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE tickets
                    SET status = ?, updated_at = ?, result_json = ?
                    WHERE ticket_id = ?
                    """,
                    (status, _utcnow(), json.dumps(result), ticket_id),
                )

    def list_tickets(self, limit: int = 50) -> list[TicketRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM tickets ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> TicketRecord:
        return TicketRecord(
            ticket_id=row["ticket_id"],
            status=row["status"],
            description=row["description"],
            affected_service=row["affected_service"],
            idempotency_key=row["idempotency_key"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            result_json=row["result_json"],
        )
