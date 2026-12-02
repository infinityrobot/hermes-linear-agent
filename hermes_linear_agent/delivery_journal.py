"""Profile-local, crash-safe receipt of signed Linear webhook deliveries.

A receipt only proves local acceptance, not exactly-once external effects.
'working' after a crash is deliberately quarantined: replaying an ambiguous
Linear mutation could repeat a write. Operators can inspect the local ledger.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from hermes_cli.config import get_hermes_home

from .webhook import SIGNATURE_HEADERS, TIMESTAMP_HEADERS, WEBHOOK_ID_HEADERS

_REPLAY_HEADERS = frozenset(name.lower() for name in (*SIGNATURE_HEADERS, *TIMESTAMP_HEADERS, *WEBHOOK_ID_HEADERS))


class DeliveryJournal:
    def __init__(self, path: Path | None = None):
        self.path = path or (get_hermes_home() / "plugin-state" / "linear-agent" / "deliveries.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                id TEXT PRIMARY KEY, digest TEXT NOT NULL, body BLOB NOT NULL,
                headers TEXT NOT NULL, profile TEXT, state TEXT NOT NULL,
                received_at REAL NOT NULL, finished_at REAL
            )""")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=1)
        try:
            os.chmod(self.path, 0o600)
            db.execute("PRAGMA busy_timeout=1000")
            # Explicitly fsync each committed receipt before HTTP 200. SQLite
            # default is typically FULL, but durable acceptance cannot rely
            # on an ambient default that a different connection may change.
            db.execute("PRAGMA synchronous=FULL")
            with db:
                yield db
        finally:
            db.close()

    def accept(self, identity: str, body: bytes, headers: dict[str, str]) -> bool:
        """Insert one receipt atomically before telling Linear HTTP 200."""
        digest = hashlib.sha256(body).hexdigest()
        # Persist only the headers needed to revalidate the signed delivery:
        # exactly the names the verifier reads, so no accepted alias is lost.
        stored_headers = {key: value for key, value in headers.items() if key.lower() in _REPLAY_HEADERS}
        with self._connect() as db:
            # Keep receipts beyond Linear's 1m/1h/6h retries; never evict
            # an ambiguous or pending receipt merely because it is old.
            db.execute(
                "DELETE FROM deliveries WHERE state IN ('done','rejected') AND finished_at<?", (time.time() - 86400,)
            )
            existing = db.execute("SELECT digest FROM deliveries WHERE id=?", (identity,)).fetchone()
            if existing:
                if existing[0] != digest:
                    raise ValueError("Delivery identity reused with different payload")
                return False
            db.execute(
                "INSERT INTO deliveries (id,digest,body,headers,profile,state,received_at) VALUES (?,?,?,?,?,'pending',?)",
                # profile stays NULL: kept for schema compatibility only.
                (identity, digest, body, json.dumps(stored_headers), None, time.time()),
            )
            return True

    def claim(self, identity: str) -> bool:
        with self._connect() as db:
            # Crash during preparation is replay-safe: no external write has
            # started yet. The side-effect boundary is advanced separately.
            cursor = db.execute(
                "UPDATE deliveries SET state='preparing' WHERE id=? AND state IN ('pending','preparing')", (identity,)
            )
            return bool(cursor.rowcount)

    def begin_effects(self, identity: str) -> None:
        with self._connect() as db:
            cursor = db.execute("UPDATE deliveries SET state='working' WHERE id=? AND state='preparing'", (identity,))
            if cursor.rowcount != 1:
                raise RuntimeError("Delivery effect boundary lost its preparing receipt")

    def complete(self, identity: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE deliveries SET state='done', finished_at=? WHERE id=? AND state IN ('preparing','working')",
                (time.time(), identity),
            )

    def reject(self, identity: str) -> None:
        """Finalize a receipt whose replay was refused for good (signature, payload, auth)."""
        with self._connect() as db:
            db.execute(
                "UPDATE deliveries SET state='rejected', finished_at=? WHERE id=? AND state IN ('pending','preparing')",
                (time.time(), identity),
            )

    def pending(self) -> list[tuple[str, bytes, dict[str, str]]]:
        with self._connect() as db:
            return [
                (identity, body, json.loads(headers))
                for identity, body, headers in db.execute(
                    "SELECT id,body,headers FROM deliveries WHERE state IN ('pending','preparing') ORDER BY received_at"
                )
            ]
