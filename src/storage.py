import json
import sqlite3
from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from pathlib import Path

import catalog
from catalog import SYSTEM_CATEGORY, Category
from categories import seed_categories
from entries import TYPE_EXPENSE, TYPE_INCOME, Entry


class SQLiteStorage:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        with self._connection(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS entries (
                    id INTEGER PRIMARY KEY,
                    day TEXT NOT NULL,
                    description TEXT NOT NULL,
                    amount REAL NOT NULL CHECK (amount >= 0),
                    category TEXT NOT NULL,
                    entry_type TEXT NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS entries_day ON entries (day, id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS categories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    keywords TEXT NOT NULL,
                    is_system INTEGER NOT NULL DEFAULT 0
                )
            """)
            db.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS recovered_messages (source TEXT PRIMARY KEY)")
            if not self._read_categories(db):
                db.executemany(
                    "INSERT INTO categories (id, name, keywords, is_system) VALUES (?, ?, ?, ?)",
                    [
                        (item.id, item.name, json.dumps(item.keywords, ensure_ascii=False), item.is_system)
                        for item in seed_categories()
                    ],
                )

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    @staticmethod
    def _insert_entry(db: sqlite3.Connection, entry: Entry) -> None:
        db.execute(
            "INSERT INTO entries (day, description, amount, category, entry_type) VALUES (?, ?, ?, ?, ?)",
            (entry.day.isoformat(), entry.description, entry.amount, entry.category, entry.entry_type),
        )

    def add_expense(self, description: str, amount: float, category: str) -> None:
        with self._connection(write=True) as db:
            self._insert_entry(db, Entry(date.today(), description, amount, category, TYPE_EXPENSE))

    def add_income(self, description: str, amount: float, category: str) -> None:
        with self._connection(write=True) as db:
            self._insert_entry(db, Entry(date.today(), description, amount, category, TYPE_INCOME))

    @staticmethod
    def _read_entries(db: sqlite3.Connection) -> list[Entry]:
        rows = db.execute(
            "SELECT day, description, amount, category, entry_type FROM entries ORDER BY day, id"
        )
        return [Entry(date.fromisoformat(day), *fields) for day, *fields in rows]

    def fetch_entries(self) -> list[Entry]:
        with self._connection() as db:
            return self._read_entries(db)

    def restore_entries(
        self,
        records: Iterable[tuple[str, Entry | None]],
        *,
        keep_distinct: Collection[str] = (),
    ) -> int:
        """Запоминает обработанные сообщения, включая явно пропущенные строки."""
        with self._connection(write=True) as db:
            existing = {_entry_key(entry) for entry in self._read_entries(db)}
            restored = 0
            for source, entry in records:
                claimed = db.execute("INSERT OR IGNORE INTO recovered_messages VALUES (?)", (source,))
                if not claimed.rowcount or entry is None:
                    continue
                key = _entry_key(entry)
                if key not in existing or source in keep_distinct:
                    self._insert_entry(db, entry)
                    existing.add(key)
                    restored += 1
            return restored

    @staticmethod
    def _read_categories(db: sqlite3.Connection) -> list[Category]:
        return [
            Category(id_, name, tuple(json.loads(keywords)), bool(is_system))
            for id_, name, keywords, is_system in db.execute(
                "SELECT id, name, keywords, is_system FROM categories ORDER BY id"
            )
        ]

    def fetch_categories(self) -> list[Category]:
        with self._connection() as db:
            return self._read_categories(db)

    def add_category(self, name: str) -> tuple[list[Category], Category]:
        with self._connection(write=True) as db:
            updated, created = catalog.add(self._read_categories(db), name)
            inserted = db.execute("INSERT INTO categories (name, keywords) VALUES (?, '[]')", (created.name,))
            created = replace(created, id=inserted.lastrowid)
            return updated[:-1] + [created], created

    def count_by_category(self, category: str) -> int:
        with self._connection() as db:
            return db.execute(
                "SELECT COUNT(*) FROM entries WHERE category = ? AND entry_type = ?",
                (category, TYPE_EXPENSE),
            ).fetchone()[0]

    @staticmethod
    def _recategorize(db: sqlite3.Connection, old_name: str, new_name: str) -> int:
        if old_name == new_name:
            return 0
        return db.execute(
            "UPDATE entries SET category = ? WHERE category = ? AND entry_type = ?",
            (new_name, old_name, TYPE_EXPENSE),
        ).rowcount

    def rename_category(self, category_id: int, name: str) -> tuple[list[Category], str, int]:
        with self._connection(write=True) as db:
            updated, old_name, new_name = catalog.rename(self._read_categories(db), category_id, name)
            db.execute("UPDATE categories SET name = ? WHERE id = ?", (new_name, category_id))
            affected = self._recategorize(db, old_name, new_name)
            return updated, new_name, affected

    def delete_category(self, category_id: int) -> tuple[list[Category], str, int]:
        with self._connection(write=True) as db:
            categories = self._read_categories(db)
            updated = catalog.delete(categories, category_id)
            removed = catalog.find(categories, category_id)
            db.execute("DELETE FROM categories WHERE id = ?", (category_id,))
            return updated, removed.name, self._recategorize(db, removed.name, SYSTEM_CATEGORY)

    def get_state(self) -> dict[str, str]:
        with self._connection() as db:
            return dict(db.execute("SELECT key, value FROM state"))

    def save_state(self, values: dict[str, str]) -> None:
        with self._connection(write=True) as db:
            db.execute("DELETE FROM state")
            db.executemany("INSERT INTO state VALUES (?, ?)", values.items())


def _entry_key(entry: Entry) -> tuple[date, str, float, str, str]:
    return (
        entry.day,
        catalog.normalize_name(entry.description).casefold(),
        entry.amount,
        catalog.normalize_name(entry.category).casefold(),
        entry.entry_type,
    )
