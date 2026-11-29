from datetime import date

import pytest

from catalog import SYSTEM_CATEGORY, CatalogError
from entries import TYPE_EXPENSE, TYPE_INCOME, Entry
from storage import SQLiteStorage


def test_database_persists_entries_categories_and_pin(tmp_path):
    path = tmp_path / "data" / "finance.sqlite3"
    storage = SQLiteStorage(path)
    _, category = storage.add_category("Спорт")
    storage.add_expense("Бассейн", 500, category.name)
    storage.add_income("Аванс", 1500, "Стабильный доход")
    storage.save_state({"pinned_message_id": "123", "pinned_period": "2026-11"})

    reopened = SQLiteStorage(path)
    assert reopened.fetch_entries() == [
        Entry(date.today(), "Бассейн", 500, "Спорт", TYPE_EXPENSE),
        Entry(date.today(), "Аванс", 1500, "Стабильный доход", TYPE_INCOME),
    ]
    assert reopened.fetch_categories()[-1] == category
    assert reopened.get_state() == {"pinned_message_id": "123", "pinned_period": "2026-11"}


def test_category_updates_keep_entries_in_sync_and_ids_stable(tmp_path):
    storage = SQLiteStorage(tmp_path / "finance.sqlite3")
    _, category = storage.add_category("Спорт")
    storage.add_expense("Бассейн", 500, category.name)
    storage.add_income("Возврат", 250, category.name)

    with pytest.raises(CatalogError):
        storage.rename_category(category.id, SYSTEM_CATEGORY)
    assert storage.count_by_category("Спорт") == 1
    assert storage.rename_category(category.id, "Бассейн")[1:] == ("Бассейн", 1)
    assert storage.delete_category(category.id)[1:] == ("Бассейн", 1)
    assert [e.category for e in storage.fetch_entries()] == [SYSTEM_CATEGORY, "Спорт"]
    assert storage.add_category("Книги")[1].id > category.id


def test_recovery_is_idempotent_and_keeps_live_expenses_separate(tmp_path):
    storage = SQLiteStorage(tmp_path / "finance.sqlite3")
    storage.add_expense("Такси", 400, "Транспорт")
    storage.add_expense("Такси", 400, "Транспорт")
    historical = Entry(date(2026, 8, 10), "Метро", 75, "Транспорт", TYPE_EXPENSE)
    records = [
        ("tg:1", historical),
        ("tg:2", Entry(historical.day, " метро ", 75, "Транспорт", TYPE_EXPENSE)),
        ("tg:3", Entry(date.today(), "такси", 400, "Транспорт", TYPE_EXPENSE)),
    ]

    assert storage.restore_entries(records) == 1
    assert storage.fetch_entries()[0] == historical
    assert len(storage.fetch_entries()) == 3
    category = next(c for c in storage.fetch_categories() if c.name == "Транспорт")
    storage.rename_category(category.id, "Поездки")
    assert storage.restore_entries(records) == 0


def test_failed_import_rolls_back_the_batch_and_can_be_retried(tmp_path):
    storage = SQLiteStorage(tmp_path / "finance.sqlite3")
    entry = Entry(date(2026, 8, 10), "Метро", 75, "Транспорт", TYPE_EXPENSE)

    def failed_batch():
        yield "tg:1", entry
        raise ValueError("Не удалось прочитать следующую строку")

    with pytest.raises(ValueError):
        storage.restore_entries(failed_batch())
    assert storage.fetch_entries() == []
    assert storage.restore_entries([("tg:1", entry)]) == 1


def test_recovery_remembers_exclusions_and_can_preserve_confirmed_separate_purchases(tmp_path):
    storage = SQLiteStorage(tmp_path / "finance.sqlite3")
    entry = Entry(date(2026, 8, 10), "Метро", 75, "Транспорт", TYPE_EXPENSE)
    records = [("tg:1", entry), ("tg:2", entry), ("tg:3", None)]

    assert storage.restore_entries(records, keep_distinct={"tg:2"}) == 2
    assert storage.restore_entries([("tg:3", Entry(entry.day, "Кофе", 300, "Другое", TYPE_EXPENSE))]) == 0
    assert storage.restore_entries(records, keep_distinct={"tg:2"}) == 0
