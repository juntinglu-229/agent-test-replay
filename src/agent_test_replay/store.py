import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Store:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.connection = sqlite3.connect(path, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS inventory (
                sku TEXT PRIMARY KEY, available INTEGER NOT NULL CHECK (available >= 0)
            );
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY, create_key TEXT NOT NULL UNIQUE,
                sku TEXT NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                status TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS reservations (
                id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS payment_attempts (
                id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
                start_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, order_id TEXT NOT NULL,
                event_type TEXT NOT NULL, occurred_at TEXT NOT NULL,
                received_at TEXT NOT NULL, idempotency_key TEXT,
                outcome TEXT NOT NULL
            );
        """)

    @contextmanager
    def transaction(self):
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield self.connection
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        else:
            self.connection.execute("COMMIT")

    def seed_inventory(self, sku: str, available: int) -> None:
        if not sku or available < 0:
            raise ValueError("sku must be nonempty and available must be nonnegative")
        with self.transaction() as db:
            db.execute("INSERT INTO inventory(sku, available) VALUES (?, ?)", (sku, available))

    def close(self) -> None:
        self.connection.close()
